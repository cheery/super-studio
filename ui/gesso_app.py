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
    compute_phrase_mask_spans,
    compute_track_bar_grid,
    engrave_phrase_to_measures,
    find_note_shell,
    note_shell_badges,
    phrase_mask_is_allowed,
    phrase_mask_max_dur,
    phrase_mask_nearest_pitch,
    slide_pitch_offset_st,
    steps_per_bar,
    track_total_beats_from_grid,
)
from core.procedural import SCALE_INTERVALS, count_progression_bars, parse_key_signature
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
from engine.finnish import align_lyrics_to_notes, syllabify_text, text_to_ipa
from engine.gesture_schema import GESTURE_STYLES
from engine.guide_synth import render_notes_to_guide
from engine.live_audio import LiveAudioEngine
from engine.recorder import StudioSessionRecorder
from engine.mixer_dsp import FX_ROLE_PRESETS, apply_gain_and_pan, evaluate_automation_samples, process_fx_chain
from engine.protocol import AudioEngine, RenderRequest, phrase_notes_to_guide_notes
from engine.stem_engine import DEFAULT_STEM_MODEL_REF
from engine.stem_planner import STEM_INSTRUMENTS, resolve_stem_instrument
from engine.voice_designer import VOICE_DESIGNER_PRESETS, list_voice_library
from engine.wasm_cartridge import WasmCartridge, discover_cartridges
from engine.wasm_fx import WasmFxCartridge, discover_fx_cartridges
from .commands import AUTOMATION_PRESETS, CommandBus, CommandResult, FX_MODULE_DEFAULTS, forced_role_for_engine, format_command
from .notation_draw import (
    StaffRenderOutput,
    compute_staff_header_width,
    draw_engraved_staff,
    recommended_staff_height,
)
from .phrase_lab_draw import (
    LAB_MAX_PITCH,
    LAB_MIN_PITCH,
    LAB_TRIM_EDGE_PX,
    LAB_VISIBLE_PITCH_ROWS,
    MotifBlockHit,
    MotifBoardRenderResult,
    draw_motif_board,
)
from .server import StudioApp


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
    repo_root = Path(__file__).resolve().parent.parent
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


def _note_dur(nt: Mapping[str, Any]) -> float:
    return float(nt.get("dur_beats", nt.get("duration_beats", 0.5)))


class GessoStudioApp:
    """Command-oriented Canvas-First Super Studio desktop UI on Gesso v3 + Gestate Audio."""

    def __init__(
        self,
        project_dir: Path | str,
        *,
        engines: Mapping[str, AudioEngine] | None = None,
        enable_audio: bool = True,
        start_audio_device: bool = False,
        audio_fade_in: bool = True,
        initial_view: str = "editor",
        show_outliner: bool = True,
        auto_sync_external: bool = True,
        external_sync_interval_sec: float = 0.25,
    ) -> None:
        self.gesso = _import_gesso()
        self.controller = StudioApp(project_dir, engines=engines)
        self.audio: LiveAudioEngine | None = None
        if enable_audio:
            self.audio = LiveAudioEngine(fade_in=audio_fade_in)
            if start_audio_device:
                self.audio.start_output()

        # Revolver-First Studio (`SPEC-016` / `WRK-020`):
        # - Launches directly into `view_mode = "editor"` (with optional `view_mode = "canvas"` Local Lineage view)
        # - `focal_node_id` determines which node & Kind Editor is open
        # - `selection_by_kind[kind]` remembers the active chambered node per kind
        norm_view = "canvas" if initial_view in ("canvas", "lineage") else "editor"
        self.view_mode: str = norm_view
        self.show_outliner: bool = bool(show_outliner)
        self._outliner_scroll: int = 0
        self._outliner_scroll_accum: float = 0.0
        self._outliner_search: str = ""
        self._outliner_only_takes: bool = False
        self._outliner_only_unplaced: bool = False
        self._outliner_newest_first: bool = True
        self._outliner_collapsed: set[str] = set()
        self.lineage_show_all: bool = False
        self.focal_node_id: str | None = None
        self.selection_by_kind: dict[str, str] = {}
        self.selected_seed_node_id: str | None = None
        self.selected_note_indices: set[int] = set()
        self._note_clipboard: list[dict[str, Any]] = []
        self._pr_marquee: dict[str, float] | None = None
        self._anchor_hit: bool = False

        # Transient edit buffers for Value / Voice editors
        self._val_edit_buf: str = ""
        self._val_edit_node_id: str | None = None
        self._voice_ref_buf: str = ""
        self._voice_ref_node_id: str | None = None

        self.snap_beats: float = 0.5
        self.pr_top_pitch: int = DEFAULT_VIEW_TOP_PITCH
        self.pr_px_per_beat: float = 48.0
        self.pr_left_beat: float = 0.0
        self._pr_scroll_accum: float = 0.0
        self._pr_hscroll_drag: bool = False
        self._pr_grid_sel: tuple[float, float] | None = None
        self._last_drum_framed_voice_id: str | None = None
        self._pr_grid_drag: dict[str, Any] | None = None
        self.phrase_view_mode: str = "piano"  # "piano" | "steps" | "score"
        self.phrase_score_clef: str = "auto"
        self.score_note_dur: float = 1.0
        self.score_note_dotted: bool = False
        self._phrase_score_out: StaffRenderOutput | None = None
        self._phrase_score_engraved: EngravedStaff | None = None
        self._score_drag: dict[str, Any] | None = None

        # Multi-Stave Partituuri (`score`) Editor state (`SPEC-032`)
        self.sc_px_per_beat: float = 52.0
        self.sc_left_beat: float = 0.0
        self.sc_scroll_y: float = 0.0
        self._sc_hscroll_drag: bool = False
        self._sc_vscroll_drag: bool = False
        self._sc_selected_staff_id: str | None = None
        self._sc_rect: tuple[float, float, float, float] = (12.0, 124.0, 1000.0, 520.0)
        self._sc_content_h: float = 360.0
        self._sc_shared_measure_x0: float = 280.0
        self._sc_shared_measure_w: float = 700.0
        self._last_policy_idle: int = -1
        self._sc_staff_renders: list[dict[str, Any]] = []
        self._live_score_sig: tuple[Any, ...] | None = None
        self.step_lane_mode: str = "auto"     # "auto" | "kit" | "scale"
        self.step_bar_idx: int = 0
        self.step_scale_octave: int = 4
        self._step_grid_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
        self._step_row_h: float = 32.0
        self._step_col_w: float = 36.0
        self._step_wheel_accum: float = 0.0
        self._hygiene_cache_ver: int = -1
        self._hygiene_cache: tuple[int, int, int] = (0, 0, 0)  # (active_stale, unused_takes, unnamed)
        self._wasm_cart_cache: list[WasmCartridge] | None = None
        self._wasm_cart_cache_ts: float = 0.0
        self._wasm_fx_cart_cache: list[WasmFxCartridge] | None = None
        self._wasm_fx_cart_cache_ts: float = 0.0
        self.show_hidden_nodes: bool = False
        self.show_transcript: bool = False
        self.show_help: bool = False
        self.show_song_info: bool = False
        self._song_title_draft: str = ""
        self._song_notes_draft: str = ""
        self.show_compose: bool = False
        self.show_voice_designer: bool = False
        self._vd_mode: str = "synth"
        self._vd_source_a: str = ""
        self._vd_source_b: str = ""
        self._vd_morph: float = 0.5
        self._vd_formant: float = 0.0
        self._vd_pitch: float = 0.0
        self._vd_breath: float = 0.15
        self._vd_grit: float = 0.08
        self._vd_bright: float = 0.0
        self._vd_nasal: float = 0.0
        self._vd_warmth: float = 0.1
        self._vd_vib: float = 18.0
        self._vd_last_info: str = ""
        self._comp_chords: str = "Am | F | C | G"
        self._comp_voicing: str = "close"
        self._comp_euc_k: str = "5"
        self._comp_euc_n: str = "8"
        self._comp_euc_rot: str = "0"
        self._comp_euc_step: str = "0.5"
        self._comp_arp_pat: str = "up"
        self._comp_arp_rate: str = "0.25"
        self._comp_arp_oct: str = "1"
        self._comp_harm_deg: str = "3"
        self._comp_partner_id: str = ""
        self._comp_rhythm_mode: str = "chord"
        self._cmd_input: str = ""

        # Floating universal right-click NodeContextMenu state
        # `{"node_id": str, "items": ..., "replace_opts": ..., "actions_y": float, "rect": (x,y,w,h)}`
        self._context_menu: dict[str, Any] | None = None
        self._ctx_rename_val: str = ""
        self._ctx_replace_target: str = ""

        self.is_playing: bool = False
        self._play_loading: bool = False
        self._play_req_seq: int = 0
        self.play_mode: str = "melody"  # "melody" | "realization" | "track"
        self._live_melody_sig: tuple[Any, ...] | None = None
        self._live_track_sig: tuple[Any, ...] | None = None
        self._warm_track_sig: tuple[Any, ...] | None = None
        self._live_realization_sig: tuple[str, str] | None = None
        self._live_pcm_cache: dict[tuple[str, int], np.ndarray] = {}
        self._live_fx_cache: dict[tuple[Any, ...], np.ndarray] = {}
        self.wasm_live_auto_recompute: bool = True
        self._wasm_live_dirty_voice_id: str | None = None
        self._wasm_live_dirty_at: float = 0.0
        self._wasm_live_debounce_sec: float = 0.18
        self._wasm_pending_kwargs: dict[str, dict[str, Any]] = {}
        self._wasm_preview_cache: dict[tuple[Any, ...], np.ndarray] = {}
        self.status_message: str = "Saved"
        self._q_lock = threading.Lock()
        self._queued_node_ids: list[str] = []
        self._rendering_node_id: str | None = None
        self._render_busy_override: bool = False
        self._q_idle_ev = threading.Event()
        self._q_idle_ev.set()
        self.render_status: str = "Idle"
        self._render_started_at: float = 0.0
        self._render_job_desc: str = ""

        # Active Piano Roll drag state
        self._pr_drag: dict[str, Any] | None = None
        self.pr_mask_phrase_id: str | None = None
        self.pr_mask_enforce: bool = True
        self._active_shell_type: str = "slide"
        self._pr_rect: tuple[float, float, float, float] = (12.0, 124.0, 840.0, 510.0)
        self._last_render_error: str | None = None

        # Track Arrangement Timeline state (`SPEC-017` + `SPEC-018` + `BUG-029`)
        self.tr_px_per_beat: float = 34.0
        self.tr_left_beat: float = 0.0
        self.tr_scroll_y: float = 0.0
        self._tr_rect: tuple[float, float, float, float] = (212.0, 124.0, 1050.0, 460.0)
        self._tr_selected_lane_id: str | None = None
        self._tr_selected_marker_beat: float | None = None
        self._tr_loop_range: tuple[float, float] | None = None
        self._tr_loop_enabled: bool = True
        self._tr_loop_max_frames: int = 0
        self._tr_ruler_drag: dict[str, Any] | None = None
        self._tr_derived_lane_ms: dict[str, dict[str, tuple[bool, bool]]] = {}
        self._tr_selected_clip_ids: set[str] = set()
        self._tr_selected_auto_ids: set[str] = set()
        self._tr_clipboard: dict[str, Any] | None = None
        self._tr_marquee: dict[str, float] | None = None
        self._tr_clip_src_id: str = ""
        self._tr_drag: dict[str, Any] | None = None
        self._tr_hscroll_drag: bool = False
        self._tr_vscroll_drag: bool = False
        self._tr_meter_bar_str: str = "5"
        self._tr_meter_change_ts: str = "3/4"
        self._tr_auto_preset: str = "fade_in"
        self._curve_rect: tuple[float, float, float, float] = (212.0, 124.0, 1020.0, 460.0)
        self._curve_selected_pt: int | None = None
        self._curve_drag: dict[str, Any] | None = None
        self._waveform_cache: dict[str, list[float]] = {}
        self._anchor_cache_key: tuple[int, str | None, str | None, int] | None = None
        self._anchor_cache_val: tuple[str | None, bool] = (None, False)

        # Mixer Console + Horizontal FX Rack state (`SPEC-017` + `SPEC-018` + `SPEC-019`)
        self.selected_mixer_channel_id: str | None = None
        self._mixer_strip_scroll: int = 0
        self._mixer_channel_slots: list[str] = []
        self._mixer_meter_rects: dict[str, tuple[float, float, float, float]] = {}
        self._mixer_fader_rects: dict[str, tuple[float, float, float, float]] = {}
        self._mixer_pan_rects: dict[str, tuple[float, float, float, float]] = {}
        self._mixer_send_rects: dict[tuple[str, str], tuple[float, float, float, float]] = {}
        self._mix_insp_sends: list[tuple[str, str]] = []
        self._mix_send_target_id: str = ""
        self._mixer_drag: dict[str, Any] | None = None
        self._fx_active_chain_id: str | None = None
        self._fx_add_type: str = "room"
        self._fx_rack_scroll: int = 0
        self._fx_bar_meta: dict[tuple[int, int], tuple[str, str, float, float, float, float]] = {}
        self._fx_pending_edits: dict[tuple[str, int, str], float] = {}
        self._fx_dirty_at: float = 0.0
        self._last_export_summary: str = ""

        # Serialized background render queue (enforces Trap T06: max 1 GPU render at a time)
        self._render_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._render_thread = threading.Thread(
            target=self._render_worker_loop, name="super-studio-render-worker", daemon=True
        )
        self._render_thread.start()

        # Optional 30 Hz live transport/meter + external project sync push thread (started in `run()`)
        self._auto_sync_external: bool = bool(auto_sync_external)
        self._external_sync_interval_sec: float = max(0.05, float(external_sync_interval_sec))
        self._last_external_sync_check: float = 0.0
        self._stop_meter_ev = threading.Event()
        self._meter_thread: threading.Thread | None = None
        self._live_audio_sync_dirty: bool = False
        self._live_audio_sync_at: float = 0.0
        self._live_audio_sync_in_flight: bool = False

        # `ƒ Lab` Focused Piano-Roll Motif Board (`SPEC-035` / `SPEC-036`)
        self._lab_board_id: str | None = None
        self._lab_selected_block_id: str | None = None
        self._lab_tool: str = "select"  # "select" | "cut" (`C` toggles)
        self._lab_cut_hover_beat: float | None = None
        self._lab_cut_hover_block_id: str | None = None
        self._lab_pitch_mode: str = "chromatic"  # "chromatic" (default) | "diatonic" (`Shift` flips during drag)
        self._lab_snap_beats: float = 1.0
        self._lab_left_beat: float = 0.0
        self._lab_px_per_beat: float = 24.0
        self._lab_top_pitch: int = 81  # A5..E3 default 30-row window
        self._lab_pal_search: str = ""
        self._lab_pal_scroll: int = 0
        self._lab_pal_scroll_accum: float = 0.0
        self._lab_right_tab: str = "fx"  # "fx" | "chords" | "euclid"
        self._lab_fx_add_kind: str = "voicing"
        self._lab_fx_scroll: int = 0
        self._lab_fx_scroll_accum: float = 0.0
        self._lab_chd_prog: str = "Am | F | C | G"
        self._lab_chd_bars: str = "auto"
        self._lab_chd_oct: str = "3"
        self._lab_chd_voicing: str = "close"
        self._lab_chd_gate: str = "0.95"
        self._lab_euc_k: str = "5"
        self._lab_euc_n: str = "8"
        self._lab_euc_rot: str = "0"
        self._lab_euc_step: str = "0.5"
        self._lab_euc_bars: str = "2"
        self._lab_euc_pitch: str = "60"
        self._lab_board_out: MotifBoardRenderResult | None = None
        self._lab_drag: dict[str, Any] | None = None
        self._lab_vscroll_drag: bool = False
        self._lab_hscroll_drag: bool = False
        self._lab_last_click_blk: str | None = None
        self._lab_last_click_ts: float = 0.0
        self._lab_wheel_accum: float = 0.0

        # Single CommandBus backing all GUI gestures, Command Bar, and `.ss` transcripts
        self.bus = CommandBus(
            self.controller,
            view_hooks={
                "on_node_selected": self._hook_node_selected,
                "on_node_replaced": self._hook_node_replaced,
                "on_node_deleted": self._hook_node_deleted,
                "on_external_sync": self._hook_external_sync,
                "on_graph_changed": self._ensure_selections,
                "on_rendered": self._hook_rendered,
                "on_mixer_live_update": self._hook_mixer_live_update,
                "enqueue_render": self._hook_enqueue_render,
                "enqueue_nodes": self._hook_enqueue_nodes,
                "transport_play": lambda mode="melody": self._start_playback(mode=mode),
                "transport_stop": self.stop_playback,
                "view_canvas": self._switch_to_canvas,
                "view_lab": self._switch_to_lab,
                "view_focus": self._focus_node,
                "focus_kind": self._focus_kind,
                "view_zoom": self._set_zoom,
                "view_snap": self._set_snap,
                "view_loop": self._set_track_loop,
                "view_mask": self._set_mask,
                "view_mask_enforce": self._set_mask_enforce,
                "view_seed": self._set_seed,
                "view_select_voice": self._set_voice,
                "view_toggle_hidden": self._set_show_hidden,
                "view_toggle_outliner": self._set_show_outliner,
                "studio_rec_start": self.start_video_recording,
                "studio_rec_stop": self.stop_video_recording,
            },
        )

        self._ensure_selections()

        self.recorder = StudioSessionRecorder()
        self._rec_last_sec_drawn: int = -1

        self.notebook = self.gesso.Notebook(
            title=f"Super Studio — {self.controller.project_dir.name}",
            background=self.gesso.Color.from_hex(0x0B1020),
            camera=self.gesso.Camera((340.0, 220.0), 0.72),
            shell_policy=self._policy_for_view(self.view_mode),
        )
        self._install_recorder_notebook_tee()
        self._wire_notebook_handlers()

    @property
    def active_lens(self) -> str:
        """Backward-compatible alias (`'graph'` <-> `'canvas'`, `'composer'` <-> `'editor'`)."""
        return "graph" if self.view_mode == "canvas" else "composer"

    @property
    def selected_note_index(self) -> int | None:
        return min(self.selected_note_indices) if self.selected_note_indices else None

    @selected_note_index.setter
    def selected_note_index(self, idx: int | None) -> None:
        self.selected_note_indices = set() if idx is None else {int(idx)}

    @property
    def _tr_selected_clip_id(self) -> str | None:
        return min(self._tr_selected_clip_ids) if self._tr_selected_clip_ids else None

    @_tr_selected_clip_id.setter
    def _tr_selected_clip_id(self, cid: str | None) -> None:
        self._tr_selected_clip_ids = set() if not cid else {str(cid)}

    @property
    def _tr_selected_auto_id(self) -> str | None:
        return min(self._tr_selected_auto_ids) if self._tr_selected_auto_ids else None

    @_tr_selected_auto_id.setter
    def _tr_selected_auto_id(self, aid: str | None) -> None:
        self._tr_selected_auto_ids = set() if not aid else {str(aid)}

    # --- Revolver Selection Properties (compatible with callers & tests) ---

    @property
    def selected_entity_id(self) -> str | None:
        return self.focal_node_id

    @selected_entity_id.setter
    def selected_entity_id(self, node_id: str | None) -> None:
        self.focal_node_id = node_id
        if node_id and node_id in self.controller.graph:
            node = self.controller.graph.get(node_id)
            self.selection_by_kind[node.kind] = node.id

    @property
    def selected_phrase_id(self) -> str | None:
        return self.selection_by_kind.get("phrase")

    @selected_phrase_id.setter
    def selected_phrase_id(self, node_id: str | None) -> None:
        if node_id is None:
            self.selection_by_kind.pop("phrase", None)
        else:
            self.selection_by_kind["phrase"] = node_id

    @property
    def selected_voice_id(self) -> str | None:
        return self.selection_by_kind.get("voice")

    @selected_voice_id.setter
    def selected_voice_id(self, node_id: str | None) -> None:
        if node_id is None:
            self.selection_by_kind.pop("voice", None)
        else:
            self.selection_by_kind["voice"] = node_id

    @property
    def selected_realization_id(self) -> str | None:
        return self.selection_by_kind.get("realization")

    @selected_realization_id.setter
    def selected_realization_id(self, node_id: str | None) -> None:
        if node_id is None:
            self.selection_by_kind.pop("realization", None)
        else:
            self.selection_by_kind["realization"] = node_id

    def _focal_node(self) -> Node | None:
        self._ensure_selections()
        if self.focal_node_id and self.focal_node_id in self.controller.graph:
            return self.controller.graph.get(self.focal_node_id)
        return None

    def _chamber_node(self, kind: str) -> Node | None:
        g = self.controller.graph
        nid = self.selection_by_kind.get(kind)
        if nid and nid in g and g.get(nid).kind == kind:
            return g.get(nid)
        if kind == "realization":
            return None
        nodes = g.nodes(kind=kind)
        if nodes:
            self.selection_by_kind[kind] = nodes[0].id
            return nodes[0]
        return None

    def close(self) -> None:
        try:
            self._commit_pending_wasm_knobs()
            self.flush_fx_slider_edits(force=True)
        except Exception:
            pass
        self._stop_meter_ev.set()
        self._render_queue.put(None)
        if self._meter_thread is not None:
            self._meter_thread.join(timeout=1.0)
            self._meter_thread = None
        try:
            self.recorder.close()
        except Exception:
            pass
        if self.audio is not None:
            self.audio.close()
            self.audio = None

    def __enter__(self) -> "GessoStudioApp":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # --- Command Execution & View Hooks ---

    def run_command(
        self,
        line: str,
        *,
        ctx: Any | None = None,
        toast: bool = True,
        from_worker: bool = False,
    ) -> CommandResult:
        res = self.bus.execute(line)
        self._ensure_selections()
        if res.ok:
            if res.verb == "project.reload":
                self.status_message = "Synced" if res.data.get("changed") else self.status_message
            elif res.verb in ("transport.play", "transport.stop"):
                self.status_message = res.summary
            else:
                self.status_message = "Saved"
            if res.verb not in ("transport.play", "transport.stop"):
                is_wasm_voice_update = False
                if res.verb == "voice.update" and isinstance(res.data, Mapping):
                    nd = res.data.get("node")
                    if isinstance(nd, Mapping) and str(nd.get("id", "")):
                        vid = str(nd["id"])
                        if vid in self.controller.graph and str(self.controller.graph.get(vid).payload.get("engine_id", "")) == "wasm_synth":
                            is_wasm_voice_update = True
                            self._schedule_wasm_live_recompute(vid)
                # In interactive desktop mode, debounce WASM slider drags off the UI thread (`BUG-041`)
                # so dragging a knob at 60 Hz never slams synchronous WASM renders / crossfades on every pixel!
                if not (is_wasm_voice_update and self._meter_thread is not None):
                    self._sync_live_audio_if_needed(
                        verb="external.reload" if res.verb == "project.reload" else res.verb,
                        from_worker=from_worker,
                    )
        else:
            self.status_message = "Error"
        if toast:
            target = ctx if ctx is not None else getattr(self.notebook, "ctx", None)
            if target is not None:
                try:
                    target.toast(res.summary if res.ok else f"Error: {res.error}")
                except Exception:
                    pass
        return res

    def _hook_external_sync(self, diff: ExternalSyncDiff) -> None:
        self._reconcile_ui_after_external_sync(diff)

    def _is_user_gesture_active(self) -> bool:
        """True while the user is mid-drag/marquee so external reloads defer smoothly (`SPEC-030`)."""
        return bool(
            self._pr_drag
            or self._pr_marquee
            or self._pr_hscroll_drag
            or self._tr_drag
            or self._tr_ruler_drag
            or self._tr_marquee
            or self._tr_hscroll_drag
            or self._tr_vscroll_drag
            or self._curve_drag
            or self._mixer_drag
        )

    def _reconcile_ui_after_external_sync(self, diff: ExternalSyncDiff) -> None:
        """Preserve focus/viewport while pruning any stale selections or transient edit buffers (`SPEC-030`)."""
        g = self.controller.graph
        self._hygiene_cache_ver = -1
        self._anchor_cache_key = None

        changed_ids = set(diff.updated) | set(diff.removed)
        if self._val_edit_node_id and self._val_edit_node_id in changed_ids:
            self._val_edit_node_id = None
        if self._voice_ref_node_id and self._voice_ref_node_id in changed_ids:
            self._voice_ref_node_id = None
        if self._context_menu is not None:
            cm_nid = str(self._context_menu.get("node_id") or "")
            if cm_nid and cm_nid not in g:
                self._context_menu = None
        if self.selected_seed_node_id and self.selected_seed_node_id not in g:
            self.selected_seed_node_id = None
        if self.selected_mixer_channel_id and self.selected_mixer_channel_id not in g:
            self.selected_mixer_channel_id = None
        if self._fx_active_chain_id and self._fx_active_chain_id not in g:
            self._fx_active_chain_id = None

        self._ensure_selections()

        # Clamp Piano Roll note selection to valid note indices on active phrase
        phrase = self._active_phrase()
        if phrase is not None:
            n_notes = len(phrase.payload.get("notes") or ())
            self.selected_note_indices = {i for i in self.selected_note_indices if 0 <= i < n_notes}
        else:
            self.selected_note_indices.clear()

        # Prune Track clip/auto/lane selections to valid IDs on active track
        track = self._active_track()
        if track is not None:
            valid_clips = {str(c.get("id", "")) for c in (track.payload.get("clips") or ())}
            valid_autos = {str(a.get("id", "")) for a in (track.payload.get("automations") or ())}
            valid_lanes = {str(ln.get("id", "")) for ln in (track.payload.get("lanes") or ())}
            self._tr_selected_clip_ids &= valid_clips
            self._tr_selected_auto_ids &= valid_autos
            if self._tr_selected_lane_id and self._tr_selected_lane_id not in valid_lanes:
                self._tr_selected_lane_id = None
        else:
            self._tr_selected_clip_ids.clear()
            self._tr_selected_auto_ids.clear()
            self._tr_selected_lane_id = None

        # Clamp curve breakpoint selection if active focal node is a curve
        focal = self._focal_node()
        if focal is not None and focal.kind == "curve":
            n_pts = len(focal.payload.get("points") or ())
            if self._curve_selected_pt is not None and not (0 <= self._curve_selected_pt < n_pts):
                self._curve_selected_pt = None
        else:
            self._curve_selected_pt = None

        self._sync_render_anchor()

    def _push_notebook_update(self) -> None:
        """Thread-safe `notebook.push_update()` serialized with `_render_studio()` (`SPEC-030`)."""
        with self.controller._lock:
            self.notebook.push_update()

    def sync_external_changes(
        self,
        *,
        force: bool = False,
        from_worker: bool = False,
        push_ui: bool = False,
    ) -> ExternalSyncDiff | None:
        """Pull external `studio.json` changes smoothly into the open UI and live audio (`SPEC-030`)."""
        if not force and (self._is_user_gesture_active() or self.render_busy):
            return None
        if not force and not self.controller.disk_has_external_change():
            return None
        diff = self.controller.sync_from_disk_if_changed(force=force)
        if diff is None or not diff.has_changes:
            return None
        with self.controller._lock:
            summary = diff.summary(self.controller.graph)
            self.bus._undo_labels.append(f"External sync ({summary})")
            self.bus._redo_labels.clear()
            self._reconcile_ui_after_external_sync(diff)
            self._sync_live_audio_if_needed(verb="external.reload", from_worker=from_worker)
            self.status_message = "Synced"
            if push_ui:
                self.notebook.push_toast(f"↻ Synced: {summary}")
                self.notebook.push_update()
        return diff

    def _hook_node_selected(self, node_id: str) -> None:
        if node_id not in self.controller.graph:
            return
        n = self.controller.graph.get(node_id)
        prev_phrase = self.selection_by_kind.get("phrase")
        self.selection_by_kind[n.kind] = n.id
        self.focal_node_id = n.id
        if n.kind == "phrase" and n.id != prev_phrase:
            self.selected_note_index = None
            self._sync_render_anchor()
        elif n.kind == "voice":
            self._sync_render_anchor()
        self._sync_live_audio_if_needed()

    def _hook_node_replaced(self, old_id: str, new_id: str) -> None:
        if self.focal_node_id == old_id:
            self.focal_node_id = new_id
        for k, nid in list(self.selection_by_kind.items()):
            if nid == old_id:
                self.selection_by_kind[k] = new_id
                if k == "phrase":
                    self.selected_note_index = None
        if self.selected_seed_node_id == old_id:
            self.selected_seed_node_id = new_id
        self._ensure_selections()
        self._sync_live_audio_if_needed()

    def _hook_node_deleted(self, node_id: str) -> None:
        with self._q_lock:
            if node_id in self._queued_node_ids:
                self._queued_node_ids.remove(node_id)
                if self._rendering_node_id is None and not self._queued_node_ids:
                    self._q_idle_ev.set()
        deleted_focal = self.focal_node_id == node_id
        deleted_kind: str | None = None
        for k, nid in list(self.selection_by_kind.items()):
            if nid == node_id:
                del self.selection_by_kind[k]
                deleted_kind = k
                if k == "phrase":
                    self.selected_note_index = None
        if deleted_focal:
            self.focal_node_id = None
        if self.selected_seed_node_id == node_id:
            self.selected_seed_node_id = None
        self._ensure_selections()
        # If focal node was deleted while in Editor view, rotate to another node of the same kind or Canvas
        if deleted_focal and self.view_mode == "editor":
            if deleted_kind and deleted_kind in self.selection_by_kind:
                self.focal_node_id = self.selection_by_kind[deleted_kind]
            elif self.focal_node_id is None:
                self._switch_to_canvas()
        self._sync_live_audio_if_needed()

    def _hook_rendered(self, res: Mapping[str, Any]) -> None:
        node_d = res["node"]
        rid = str(node_d["id"])
        self.selection_by_kind["realization"] = rid
        rn = self.controller.graph.get(rid)
        if rn.origin is not None and hasattr(rn.origin, "inputs") and rn.origin.inputs.get("seed"):
            sid = rn.origin.inputs["seed"][0]
            if sid in self.controller.graph:
                self.selected_seed_node_id = sid
        self._anchor_hit = bool(res.get("cache_hit"))
        self._anchor_cache_key = None
        if res.get("queued"):
            self.render_status = "Queued..."
        else:
            self.render_status = "Anchored (cached)" if self._anchor_hit else "Ready"
            self._sync_live_audio_if_needed()

    @property
    def render_busy(self) -> bool:
        """True whenever a node is actively rendering or waiting in the background FIFO queue (`SPEC-023`)."""
        with self._q_lock:
            return self._render_busy_override or self._rendering_node_id is not None or bool(self._queued_node_ids)

    @render_busy.setter
    def render_busy(self, val: bool) -> None:
        with self._q_lock:
            self._render_busy_override = bool(val)

    def render_node_status(self, node_id: str) -> str | None:
        """Return `'rendering'`, `'queued'`, or `None` for `node_id` in the live background queue."""
        with self._q_lock:
            if self._rendering_node_id == node_id:
                return "rendering"
            if node_id in self._queued_node_ids:
                return "queued"
            return None

    def render_queue_position(self, node_id: str) -> int:
        """Return `0` if actively rendering, `1..N` for queued position, or `-1` if not queued."""
        with self._q_lock:
            if self._rendering_node_id == node_id:
                return 0
            try:
                return self._queued_node_ids.index(node_id) + 1
            except ValueError:
                return -1

    def render_queue_count(self) -> int:
        with self._q_lock:
            return (1 if self._rendering_node_id is not None else 0) + len(self._queued_node_ids)

    def wait_for_render_queue(self, timeout: float = 15.0) -> bool:
        """Block until the background render queue is completely idle (used in deterministic tests)."""
        return self._q_idle_ev.wait(timeout=timeout)

    def _hook_enqueue_nodes(self, node_ids: Sequence[str]) -> None:
        """Enqueue one or more stale/placeholder node IDs onto the serialized background FIFO worker."""
        added: list[str] = []
        with self._q_lock:
            for raw_id in node_ids:
                nid = str(raw_id)
                if not nid or nid == self._rendering_node_id or nid in self._queued_node_ids:
                    continue
                self._queued_node_ids.append(nid)
                added.append(nid)
            if self._rendering_node_id is not None or self._queued_node_ids:
                self._q_idle_ev.clear()
            total = (1 if self._rendering_node_id is not None else 0) + len(self._queued_node_ids)
        if not added:
            return
        if not self._render_job_desc:
            g = self.controller.graph
            first_n = g.get(added[0]) if added[0] in g else None
            self._render_job_desc = _display_name(first_n) if first_n is not None else added[0]
            self._render_started_at = time.monotonic()
        self.render_status = f"Queued ({total})"
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_render", self._build_render_overlay())
        for nid in added:
            self._render_queue.put({"kind": "recompute_node", "node_id": nid})

    def _hook_enqueue_render(
        self,
        phrase_id: str,
        voice_id: str,
        seed: int,
        engine_id: str | None,
        async_mode: bool,
        seed_node_id: str | None = None,
    ) -> None:
        job: dict[str, Any] = {
            "phrase_id": phrase_id,
            "voice_id": voice_id,
            "seed": seed,
            "engine_id": engine_id,
        }
        if seed_node_id:
            job["seed_node_id"] = seed_node_id
        if not async_mode:
            self._execute_render_job(job, push=False)
            return
        res = self.controller.prepare_render_placeholder(job)
        self._hook_rendered(res)
        if not res.get("cache_hit"):
            self._hook_enqueue_nodes([str(res["node"]["id"])])

    def _switch_to_canvas(self) -> None:
        self._context_menu = None
        self.view_mode = "canvas"
        self._sync_shell_policy()

    def _switch_to_lab(self) -> None:
        self._context_menu = None
        self.view_mode = "lab"
        bd = self._active_lab_board()
        if bd is not None:
            self._lab_board_id = bd.id
            self.selected_phrase_id = bd.id
            self.focal_node_id = bd.id
        self._sync_shell_policy()

    def _focus_node(self, node_id: str, open_editor: bool = True) -> None:
        """Revolver focus: chamber `node_id` under its kind, set `focal_node_id`, and open its Kind Editor."""
        self._context_menu = None
        if node_id not in self.controller.graph:
            return
        self._hook_node_selected(node_id)
        if open_editor:
            self.view_mode = "editor"
        else:
            self.view_mode = "canvas"
        self._sync_shell_policy()

    def _focus_kind(self, kind: str, open_editor: bool = True) -> str | None:
        """Rotate Revolver to the chambered node of `kind` (selecting first of that kind if empty)."""
        node = self._chamber_node(kind)
        if node is None:
            g = self.controller.graph
            nodes = g.nodes(kind=kind)
            if not nodes:
                return None
            node = nodes[-1] if kind == "realization" else nodes[0]
        self._focus_node(node.id, open_editor=open_editor)
        return node.id

    def _set_zoom(self, px_per_beat: float) -> None:
        self.pr_px_per_beat = max(PR_ZOOM_MIN, min(PR_ZOOM_MAX, float(px_per_beat)))
        self._set_pr_left_beat(self.pr_left_beat)

    def _install_recorder_notebook_tee(self) -> None:
        """Tee outbound Gesso NDJSON updates and widget clicks into `self.recorder` (`SPEC-038` / `BUG-048`)."""
        nb = self.notebook
        orig_write = nb._write_messages_unlocked
        orig_build = nb.build_update_messages
        orig_handle = nb.handle_event
        self._rec_widget_centers: dict[str, tuple[float, float]] = {}

        def _rec_logical_vp() -> tuple[int, int]:
            lv = self._logical_viewport()
            return (max(320, int(round(lv[0]))), max(240, int(round(lv[1]))))

        def _teed_write(out: Any, messages: list[dict[str, object]]) -> None:
            orig_write(out, messages)
            if self.recorder.is_recording and messages:
                self.recorder.record_messages(messages, viewport=_rec_logical_vp())

        def _teed_build() -> list[dict[str, object]]:
            msgs = orig_build()
            if self.recorder.is_recording and getattr(nb, "_live_out_stream", None) is None and msgs:
                self.recorder.record_messages(msgs, viewport=_rec_logical_vp())
            return msgs

        def _teed_handle(event: dict[str, Any]) -> list[dict[str, object]]:
            if self.recorder.is_recording and isinstance(event, dict):
                et = str(event.get("type", ""))
                if et == "widget_event":
                    wid = str(event.get("id", ""))
                    ctr = self._rec_widget_centers.get(wid)
                    if ctr is not None:
                        self.recorder.record_cursor(ctr[0], ctr[1], clicked=True)
                elif et == "pointer_up":
                    scr = event.get("screen")
                    if isinstance(scr, list) and len(scr) >= 2:
                        self.recorder.record_cursor(float(scr[0]), float(scr[1]), clicked=False)
            return orig_handle(event)

        nb._write_messages_unlocked = _teed_write  # type: ignore[method-assign]
        nb.build_update_messages = _teed_build  # type: ignore[method-assign]
        nb.handle_event = _teed_handle  # type: ignore[method-assign]

    def start_video_recording(
        self,
        *,
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
        stem: str = "",
    ) -> Path:
        """Start recording YouTube 1080p video + bit-exact 48 kHz studio audio (`SPEC-038`)."""
        if self.recorder.is_recording:
            raise RuntimeError("Recording already in progress")
        lv = self._logical_viewport()
        vp = (max(640, int(round(lv[0]))), max(480, int(round(lv[1]))))
        # Capture frame-0 snapshot cleanly before arming so frame 0 is never blank!
        init_msgs = self.notebook.build_update_messages()
        rec_dir = self.controller.project_dir / "recordings"
        self._rec_last_sec_drawn = 0
        mp4_p = self.recorder.start(
            rec_dir,
            audio_engine=self.audio,
            initial_msgs=init_msgs,
            viewport=vp,
            fps=int(fps),
            target_width=int(width),
            target_height=int(height),
            stem=stem,
        )
        self.status_message = f"● REC {mp4_p.name} (F9 to stop)"
        return mp4_p

    def stop_video_recording(
        self,
        *,
        wait: bool = False,
        software: bool | None = None,
    ) -> Path | None:
        """Stop recording and assemble the YouTube 1080p MP4 in the background (or synchronously if `wait=True`)."""
        if not self.recorder.is_recording:
            return None

        def _on_prog(frac: float) -> None:
            pct = int(round(frac * 100.0))
            self.status_message = f"⏳ Exporting MP4 {pct}%"

        def _on_done(out_p: Path | None, err: str | None) -> None:
            if out_p is not None:
                self.status_message = f"✓ Saved {out_p.parent.name}/{out_p.name}"
            elif err:
                self.status_message = f"MP4 export failed: {err[:72]}"
            try:
                self._push_notebook_update()
            except Exception:
                pass

        res = self.recorder.stop(wait_export=bool(wait), software=software, on_progress=_on_prog, on_done=_on_done)
        self._rec_last_sec_drawn = -1
        if res is not None and not wait:
            self.status_message = f"⏳ Exporting {res.mp4_path.name}..."
        return res.mp4_path if res is not None else None

    def toggle_video_recording(self, ctx: Any | None = None) -> None:
        if self.recorder.is_exporting:
            if ctx is not None:
                ctx.toast(f"Exporting MP4 ({int(round(self.recorder.export_progress * 100))}%)...")
            return
        if self.recorder.is_recording:
            mp4_p = self.stop_video_recording(wait=False)
            if ctx is not None and mp4_p is not None:
                ctx.toast(f"Exporting YouTube 1080p MP4 -> recordings/{mp4_p.name}")
        else:
            try:
                mp4_p = self.start_video_recording()
                if ctx is not None:
                    ctx.toast(f"● Recording 1080p + 48kHz audio -> recordings/{mp4_p.name} (F9 to stop)")
            except Exception as exc:
                self.status_message = f"Rec error: {exc}"
                if ctx is not None:
                    ctx.toast(str(exc))
        if ctx is not None:
            self._render_studio(ctx)

    def _set_snap(self, snap_beats: float) -> None:
        self.snap_beats = max(0.0625, float(snap_beats))

    def _compute_track_loop_frames(self, max_frames: int) -> tuple[int, int]:
        """Return `(loop_start_frame, loop_end_frame)` for active Track loop selection (`WRK-049`)."""
        mx = max(1, int(max_frames))
        if not self._tr_loop_enabled or self._tr_loop_range is None or self.audio is None:
            return 0, mx
        b0, b1 = self._tr_loop_range
        if b1 <= b0 + 1e-4:
            return 0, mx
        sr = self.audio.sample_rate
        spb = 60.0 / max(30.0, float(self._get_bpm()))
        f0 = max(0, min(mx - 1, int(round(b0 * spb * sr))))
        f1 = max(f0 + max(1, int(0.05 * sr)), int(round(b1 * spb * sr)))
        f1 = min(mx, f1)
        if f1 <= f0 + 1:
            return 0, mx
        return f0, f1

    def _apply_track_loop_to_audio(self, *, seek_if_outside: bool = True) -> None:
        """Immediately update native C `gestate_host_loop` bounds while Track playback is active (< 0.1 ms)."""
        if self.audio is None or self.play_mode != "track" or self._tr_loop_max_frames <= 0:
            return
        f0, f1 = self._compute_track_loop_frames(self._tr_loop_max_frames)
        self.audio.set_loop(f0, f1)
        if seek_if_outside:
            cur_pos = int(self.audio.position)
            if cur_pos < f0 or cur_pos >= f1:
                self.audio.seek(f0)

    def _set_track_loop(self, b0: float | None, b1: float | None, action: str = "set") -> None:
        if action == "clear":
            self._tr_loop_range = None
            self._tr_loop_enabled = False
        elif action == "toggle":
            if self._tr_loop_range is None:
                tr = self._active_track()
                if tr is not None:
                    bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4"))
                    s0 = math.floor(self.tr_left_beat / max(1.0, bpb)) * bpb
                    e0 = min(self._tr_total_beats(tr), s0 + bpb * 4.0)
                    if e0 > s0 + 0.25:
                        self._tr_loop_range = (round(s0, 4), round(e0, 4))
                        self._tr_loop_enabled = True
            else:
                self._tr_loop_enabled = not self._tr_loop_enabled
        elif b0 is not None and b1 is not None and b1 > b0:
            self._tr_loop_range = (round(float(b0), 4), round(float(b1), 4))
            self._tr_loop_enabled = True
        self._apply_track_loop_to_audio(seek_if_outside=True)

    def _set_mask(self, phrase_id: str | None) -> None:
        """Persist Phrase Mask reference onto the active `phrase` node's metadata (`SPEC-037`)."""
        p = self._active_phrase()
        if p is None:
            self.pr_mask_phrase_id = phrase_id if (phrase_id and phrase_id in self.controller.graph) else None
            return
        if phrase_id and phrase_id in self.controller.graph and phrase_id != p.id:
            patch: dict[str, Any] = {"mask_phrase_id": phrase_id}
            if "mask_enforce" not in p.metadata:
                patch["mask_enforce"] = True
            self.controller.update_metadata(p.id, patch)
            self.pr_mask_phrase_id = phrase_id
            self.pr_mask_enforce = bool(self.controller.graph.get(p.id).metadata.get("mask_enforce", True))
        else:
            self.controller.update_metadata(p.id, {"mask_phrase_id": None, "mask_enforce": None})
            self.pr_mask_phrase_id = None
            self.pr_mask_enforce = True

    def _set_mask_enforce(self, enforce: bool) -> None:
        """Persist Phrase Mask `Lock`/`Free` mode onto the active `phrase` node's metadata (`SPEC-037`)."""
        self.pr_mask_enforce = bool(enforce)
        p = self._active_phrase()
        if p is not None and p.metadata.get("mask_phrase_id"):
            self.controller.update_metadata(p.id, {"mask_enforce": bool(enforce)})

    def _active_mask_phrase(self, active_phrase: Node | None = None) -> Node | None:
        """Return the active `phrase` node's persisted Phrase Mask (`SPEC-037`), ignoring deleted/self refs."""
        p = active_phrase if active_phrase is not None else self._active_phrase()
        if p is None:
            return None
        mid = str(p.metadata.get("mask_phrase_id") or "").strip()
        if not mid or mid == p.id or mid not in self.controller.graph:
            return None
        mn = self.controller.graph.get(mid)
        if mn.kind != "phrase":
            return None
        self.pr_mask_phrase_id = mn.id
        self.pr_mask_enforce = bool(p.metadata.get("mask_enforce", True))
        return mn

    def _active_mask_enforced(self, active_phrase: Node | None = None) -> bool:
        p = active_phrase if active_phrase is not None else self._active_phrase()
        if p is None:
            return bool(self.pr_mask_enforce)
        return bool(p.metadata.get("mask_enforce", True))

    def _ensure_seed_node(self) -> Node:
        """Return the real DAG `decimal` node backing the Render Bar's RNG/Seed field (`BUG-021`)."""
        g = self.controller.graph
        if self.selected_seed_node_id and self.selected_seed_node_id in g:
            sn = g.get(self.selected_seed_node_id)
            if sn.kind == "decimal":
                return sn
        # Reuse an existing seed node (unit="seed") if one already exists in the graph
        for n in g.nodes(kind="decimal"):
            if str(n.payload.get("unit", "")).lower() == "seed":
                self.selected_seed_node_id = n.id
                return n
        # Create one clean starter seed node without polluting Undo history
        had_undo = g.can_undo
        sn = g.create_node("decimal", {"value": Decimal("42"), "unit": "seed"}, name="", label="Render Seed")
        if not had_undo:
            g._undo_stack.clear()
        self.controller._save()
        self.selected_seed_node_id = sn.id
        return sn

    @property
    def seed_value(self) -> int:
        return int(self._ensure_seed_node().as_decimal())

    def _set_seed(self, seed_val: int) -> None:
        """Select or update a non-destructive DAG `decimal` seed node and snap the render ship-anchor."""
        val = int(seed_val)
        g = self.controller.graph
        # 1. Ship-anchor check: if an existing clip already matches `(phrase, voice, val)`, point to its seed node!
        if self.selected_phrase_id and self.selected_voice_id:
            anchored = self.controller.resolve_render_anchor(
                self.selected_phrase_id, self.selected_voice_id, seed=val
            )
            if anchored is not None and anchored.origin is not None and hasattr(anchored.origin, "inputs"):
                if anchored.origin.inputs.get("seed"):
                    sid = anchored.origin.inputs["seed"][0]
                    if sid in g:
                        self.selected_seed_node_id = sid
                        self.selected_realization_id = anchored.id
                        self._anchor_hit = True
                        return
        # 2. Update current seed node in place ONLY if it's editable and not guarding an existing take (`BUG-011`)
        cur = self._ensure_seed_node()
        if cur.is_editable and len(g.downstream(cur.id, recursive=False)) == 0:
            self.controller.update_node(cur.id, {"payload": {"value": Decimal(str(val)), "unit": "seed"}})
        else:
            # Find an unused editable seed node or create a fresh one so prior takes never go STALE!
            reused = next(
                (
                    n for n in g.nodes(kind="decimal")
                    if str(n.payload.get("unit", "")).lower() == "seed"
                    and n.is_editable
                    and len(g.downstream(n.id, recursive=False)) == 0
                ),
                None,
            )
            if reused is not None:
                self.controller.update_node(reused.id, {"payload": {"value": Decimal(str(val)), "unit": "seed"}})
                self.selected_seed_node_id = reused.id
            else:
                res = self.controller.create_node({
                    "kind": "decimal",
                    "name": "",
                    "label": f"Seed ({val})",
                    "payload": {"value": Decimal(str(val)), "unit": "seed"},
                })
                self.selected_seed_node_id = str(res["node"]["id"])
        self._sync_render_anchor()

    def _auto_frame_drum_map(self) -> None:
        """Auto-scroll Piano Roll to frame active drum kit pitches when selecting a drum WASM voice (`WRK-047`)."""
        dmap = self._active_drum_map()
        if not dmap:
            return
        lo_p = min(dmap.keys())
        hi_p = max(dmap.keys())
        vis_lo = self.pr_top_pitch - VISIBLE_PITCH_ROWS + 1
        vis_hi = self.pr_top_pitch
        if lo_p < vis_lo or hi_p > vis_hi:
            self.pr_top_pitch = max(MIN_PITCH + VISIBLE_PITCH_ROWS - 1, min(MAX_PITCH, hi_p + 3))

    def _set_voice(self, voice_id: str) -> None:
        if voice_id in self.controller.graph:
            self.selected_voice_id = voice_id
            self._auto_frame_drum_map()
            self._sync_render_anchor()

    def _sync_render_anchor(self) -> None:
        """Ship-anchor resolution: snap `selected_realization_id` to any existing clip for `(phrase, voice, seed)`."""
        if not self.selected_phrase_id or not self.selected_voice_id:
            self.selected_realization_id = None
            self._anchor_hit = False
            self._anchor_cache_key = None
            return
        g = self.controller.graph
        if self.selected_phrase_id not in g or self.selected_voice_id not in g:
            self.selected_realization_id = None
            self._anchor_hit = False
            self._anchor_cache_key = None
            return
        cache_key = (g.version, self.selected_phrase_id, self.selected_voice_id, self.seed_value)
        if self._anchor_cache_key == cache_key:
            self.selected_realization_id, self._anchor_hit = self._anchor_cache_val
            return
        self._anchor_cache_key = cache_key
        anchored = self.controller.resolve_render_anchor(
            self.selected_phrase_id, self.selected_voice_id, seed=self.seed_value
        )
        if anchored is not None:
            self.selected_realization_id = anchored.id
            self._anchor_hit = True
        else:
            # Keep pointing at a matching `pending=True` placeholder take for `(phrase, voice, seed)` (`SPEC-023`)
            cur_rid = self.selected_realization_id
            keep_id: str | None = None
            if cur_rid and cur_rid in g:
                cn = g.get(cur_rid)
                if cn.kind == "realization" and (bool(cn.payload.get("pending")) or self.render_node_status(cur_rid) is not None):
                    orig = cn.origin
                    if orig is not None and hasattr(orig, "inputs"):
                        if (
                            orig.inputs.get("phrase") == (self.selected_phrase_id,)
                            and orig.inputs.get("voice") == (self.selected_voice_id,)
                        ):
                            keep_id = cur_rid
            if keep_id is None:
                for cand in reversed(g.nodes(kind="realization")):
                    if not (bool(cand.payload.get("pending")) or self.render_node_status(cand.id) is not None):
                        continue
                    orig = cand.origin
                    if orig is None or not hasattr(orig, "inputs"):
                        continue
                    if orig.inputs.get("phrase") != (self.selected_phrase_id,) or orig.inputs.get("voice") != (self.selected_voice_id,):
                        continue
                    if "seed" in orig.inputs and orig.inputs["seed"] and orig.inputs["seed"][0] in g:
                        c_seed = int(g.get(orig.inputs["seed"][0]).as_decimal())
                    else:
                        c_seed = int(orig.params.get("seed", 42))
                    if c_seed == self.seed_value:
                        keep_id = cand.id
                        break
            self.selected_realization_id = keep_id
            self._anchor_hit = False
        self._anchor_cache_val = (self.selected_realization_id, self._anchor_hit)

    def _set_show_hidden(self, val: bool | None) -> None:
        self.show_hidden_nodes = (not self.show_hidden_nodes) if val is None else bool(val)

    def _set_show_outliner(self, val: bool | None) -> None:
        self.show_outliner = (not self.show_outliner) if val is None else bool(val)

    def _content_bounds(self, vw: float) -> tuple[float, float]:
        """Return `(left_x, width)` of the main editor workspace accounting for the collapsible DAG Outliner Rail."""
        if self.view_mode == "editor" and self.show_outliner:
            left_x = 12.0 + OUTLINER_W + 8.0
            return left_x, max(540.0, vw - left_x - 12.0)
        return 12.0, max(540.0, vw - 24.0)

    def _sync_shell_policy(self) -> None:
        pol = self._policy_for_view(self.view_mode)
        self.notebook.shell_policy = pol
        try:
            self.notebook.ctx.set_shell_policy(pol)
        except Exception:
            pass

    # --- Helpers & State Selection ---

    def _policy_for_view(self, mode: str) -> Any:
        is_canvas = mode == "canvas"
        return self.gesso.ShellPolicy(
            show_hud=False,
            show_minimap=is_canvas,
            camera_pan=is_canvas,
            camera_zoom=is_canvas,
            escape_exits=False,
            default_hotkeys=False,
            idle_fps=30 if (is_canvas or self.is_playing or self._play_loading or self.render_busy) else 0,
        )

    def _phrases(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="phrase"))

    def _scores(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="score"))

    def _voices(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="voice"))

    def _tracks(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="track"))

    def _mix_boards(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="mix_board"))

    def _active_score(self) -> Node | None:
        self._ensure_selections()
        focal = self._focal_node()
        if focal is not None and focal.kind == "score":
            return focal
        sid = self.selection_by_kind.get("score")
        if sid and sid in self.controller.graph:
            return self.controller.graph.get(sid)
        scs = self._scores()
        return scs[0] if scs else None

    def _score_key(self, score: Node | None) -> str:
        if score is not None:
            k = str(score.payload.get("key") or "").strip()
            if k:
                return k
        return self._get_key()

    def _score_time_sig(self, score: Node | None) -> str:
        if score is not None:
            ts = str(score.payload.get("time_sig") or "").strip()
            if ts:
                return ts
        return "4/4"

    def _score_total_beats(self, score: Node | None) -> float:
        if score is None:
            return 16.0
        bpb = beats_per_bar(self._score_time_sig(score))
        bars = max(1.0, float(Decimal(str(score.payload.get("length_bars", 4)))))
        g = self.controller.graph
        for st in score.payload.get("staves") or ():
            pid = str(st.get("phrase_id", ""))
            if pid in g and g.get(pid).kind == "phrase":
                bars = max(bars, float(Decimal(str(g.get(pid).payload.get("length_bars", 4)))))
        return max(bpb, round(bars * bpb, 4))

    def _effective_score_note_dur(self) -> float:
        base = max(0.25, float(self.score_note_dur))
        return round(base * (1.5 if self.score_note_dotted else 1.0), 4)

    def _set_sc_left_beat(self, val: float) -> None:
        sc_node = self._active_score()
        total_b = self._score_total_beats(sc_node)
        vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
        max_l = max(0.0, total_b - vis_b + 1.0)
        self.sc_left_beat = max(0.0, min(max_l, float(val)))

    def _sc_max_scroll_y(self) -> float:
        _sx, _sy, _sw, sh = self._sc_rect
        vis_h = max(80.0, sh - SC_HSCROLL_H)
        return max(0.0, self._sc_content_h - vis_h)

    def _set_sc_scroll_y(self, val: float) -> None:
        self.sc_scroll_y = max(0.0, min(self._sc_max_scroll_y(), float(val)))

    def _active_track(self) -> Node | None:
        self._ensure_selections()
        focal = self._focal_node()
        if focal is not None and focal.kind == "track":
            return focal
        tid = self.selection_by_kind.get("track")
        if tid and tid in self.controller.graph:
            return self.controller.graph.get(tid)
        ts = self._tracks()
        return ts[0] if ts else None

    def _active_mix_board(self) -> Node | None:
        self._ensure_selections()
        focal = self._focal_node()
        if focal is not None and focal.kind == "mix_board":
            return focal
        bid = self.selection_by_kind.get("mix_board")
        if bid and bid in self.controller.graph:
            return self.controller.graph.get(bid)
        master = self.controller.graph.get_tag_node("project.master")
        if master is not None and master.kind == "mix_board":
            return master
        bds = self._mix_boards()
        return bds[0] if bds else None

    def _resolve_decimal_param(self, node: Node, ref_key: str, fallback_key: str, default: float) -> float:
        g = self.controller.graph
        nid = node.payload.get(ref_key)
        if nid and str(nid) in g and g.get(str(nid)).kind == "decimal":
            return float(g.get(str(nid)).as_decimal())
        raw = node.payload.get(fallback_key)
        return float(raw) if raw is not None else float(default)

    def _channel_gain_db(self, node: Node) -> float:
        return self._resolve_decimal_param(node, "gain_node_id", "gain_db", 0.0)

    def _channel_pan(self, node: Node) -> float:
        return self._resolve_decimal_param(node, "pan_node_id", "pan", 0.0)

    def _channel_fx_modules(self, node: Node | None) -> list[dict[str, Any]]:
        if node is None:
            return []
        g = self.controller.graph
        fx_id = str(node.payload.get("fx_chain_node_id") or "")
        if fx_id and fx_id in g and g.get(fx_id).kind == "fx_chain":
            return list(g.get(fx_id).payload.get("modules") or ())
        return list(node.payload.get("fx") or ())

    def _hook_mixer_live_update(self, node_id: str, field: str, value: Any) -> None:
        """Push tactile `< 10 ms` fader/pan/mute/solo changes straight to Gestate `LiveAudioEngine`."""
        if self.audio is None or node_id not in self.controller.graph:
            return
        node = self.controller.graph.get(node_id)
        if node.kind == "mix_board" and field == "gain_db":
            self.audio.set_master_gain_db(float(value))
            return
        if node.kind == "mix_channel":
            ch_key = str(node.payload.get("channel_key") or node.id)
            if field == "gain_db":
                self.audio.set_channel_gain_db(ch_key, float(value))
            elif field == "pan":
                self.audio.set_channel_pan(ch_key, float(value))
            elif field in ("mute", "muted"):
                self.audio.set_channel_mute(ch_key, bool(value))
            elif field == "solo":
                self.audio.set_channel_solo(ch_key, bool(value))

    def _bpm_node(self) -> Node | None:
        return self.controller.graph.get_tag_node("project.bpm")

    def _key_node(self) -> Node | None:
        return self.controller.graph.get_tag_node("project.key")

    def _get_bpm(self) -> float:
        bn = self._bpm_node()
        if bn is not None and bn.kind == "decimal":
            return float(bn.as_decimal())
        return 120.0

    def _get_key(self) -> str:
        kn = self._key_node()
        if kn is not None and kn.kind == "text":
            return kn.as_text()
        return "C major"

    def _ensure_selections(self) -> None:
        g = self.controller.graph
        # Prune deleted IDs from Revolver chambers
        for k in list(self.selection_by_kind.keys()):
            nid = self.selection_by_kind[k]
            if nid not in g or g.get(nid).kind != k:
                del self.selection_by_kind[k]
        # Default chambers for core domain kinds
        for kind in ("phrase", "score", "voice", "track", "mix_board"):
            if kind not in self.selection_by_kind:
                nodes = g.nodes(kind=kind)
                if nodes:
                    self.selection_by_kind[kind] = nodes[0].id
        if not self.focal_node_id or self.focal_node_id not in g:
            self.focal_node_id = (
                self.selection_by_kind.get("phrase")
                or self.selection_by_kind.get("voice")
                or (g.nodes()[0].id if g.nodes() else None)
            )
        self._ensure_seed_node()
        # Keep realization chamber anchored to active (phrase, voice, seed) unless user explicitly focused a take
        focal = g.get(self.focal_node_id) if (self.focal_node_id and self.focal_node_id in g) else None
        if focal is None or focal.kind != "realization":
            self._sync_render_anchor()

    def _active_phrase(self) -> Node | None:
        self._ensure_selections()
        if self.selected_phrase_id and self.selected_phrase_id in self.controller.graph:
            return self.controller.graph.get(self.selected_phrase_id)
        return None

    def _active_voice(self) -> Node | None:
        self._ensure_selections()
        if self.selected_voice_id and self.selected_voice_id in self.controller.graph:
            return self.controller.graph.get(self.selected_voice_id)
        return None

    def _realizations_for_phrase(self, phrase_id: str) -> list[Node]:
        out: list[Node] = []
        for n in self.controller.graph.nodes(kind="realization"):
            if n.origin is not None and hasattr(n.origin, "inputs"):
                if phrase_id in n.origin.inputs.get("phrase", ()):
                    out.append(n)
        return out

    def _phrase_lyrics(self, phrase: Node) -> str:
        lnid = phrase.payload.get("lyrics_node_id")
        if lnid and str(lnid) in self.controller.graph:
            return self.controller.graph.get(str(lnid)).as_text()
        return str(phrase.payload.get("lyrics_text", ""))

    # --- Universal Right-Click NodeContextMenu (`SPEC-015` §4.2) ---

    def _build_context_menu_items(self, node: Node) -> list[tuple[str, str, int]]:
        """Build kind-aware `(label, canonical_command, accent_hex)` rows for any DAG node."""
        nid = node.id
        items: list[tuple[str, str, int]] = []
        if node.kind == "decimal":
            val = node.as_decimal()
            unit = str(node.payload.get("unit", "")).lower()
            is_bpm = unit == "bpm" or "project.bpm" in self.controller.graph.tags_for_node(nid)
            if not is_bpm or Decimal("30") <= val * Decimal("0.5") <= Decimal("260"):
                items.append((
                    "× 0.5 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="scale", factor="0.5", replace_id=nid),
                    0xF59E0B,
                ))
            if not is_bpm or Decimal("30") <= val * Decimal("2") <= Decimal("260"):
                items.append((
                    "× 2 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="scale", factor="2", replace_id=nid),
                    0xF59E0B,
                ))
            if not is_bpm or Decimal("30") <= val + Decimal("10") <= Decimal("260"):
                items.append((
                    "+ 10 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="offset", delta="10", replace_id=nid),
                    0x38BDF8,
                ))
            if not is_bpm or Decimal("30") <= val - Decimal("10") <= Decimal("260"):
                items.append((
                    "- 10 (Derive & Replace)",
                    format_command("decimal.derive", nid, op="offset", delta="-10", replace_id=nid),
                    0x38BDF8,
                ))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid, rebind_tags=True), 0x22C55E))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Node (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Node", format_command("node.delete", nid), 0xEF4444))
        elif node.kind == "phrase":
            items.append(("♪ Open Editor", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append((
                "Transpose -12 & Replace",
                format_command("phrase.transpose", nid, semitones=-12, replace_id=nid),
                0xA855F7,
            ))
            items.append((
                "Transpose +12 & Replace",
                format_command("phrase.transpose", nid, semitones=12, replace_id=nid),
                0xA855F7,
            ))
            items.append((
                "Arpeggiate (Up 1/16)",
                format_command("phrase.arpeggiate", nid, pattern="up", rate=0.25),
                0x0EA5E9,
            ))
            items.append((
                "Harmonize (+3rd Layer)",
                format_command("phrase.harmonize", nid, degree=3, include_source=True),
                0x22C55E,
            ))
            items.append(("Repeat ×2", format_command("phrase.repeat", nid, times=2), 0x6366F1))
            items.append(("Detect Key → #key", format_command("key.detect", nid, bind=True), 0x818CF8))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Phrase (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Phrase", format_command("node.delete", nid), 0xEF4444))
        elif node.kind == "score":
            items.append(("♬ Open Partituuri", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("✦ Render → Track", format_command("score.to_track", nid, seed=self.seed_value, **{"async": True}), 0xA855F7))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Score (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Score", format_command("node.delete", nid), 0xEF4444))
        else:
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid, rebind_tags=True), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Node (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Node", format_command("node.delete", nid), 0xEF4444))
        return items

    def _replaceable_named_nodes(self, node: Node) -> list[tuple[str, str]]:
        """Return cycle-safe `(node_id, display_name)` candidates of the same `kind` with a user name."""
        g = self.controller.graph
        out: list[tuple[str, str]] = []
        for cand in g.named_nodes(kind=node.kind):
            if cand.id == node.id:
                continue
            if node.id in g.upstream(cand.id, recursive=True, include_structural=True):
                continue
            lbl = _display_name(cand)
            out.append((cand.id, (lbl[:18] + "…") if len(lbl) > 19 else lbl))
        return out

    def _logical_viewport(self, ctx: Any | None = None) -> tuple[float, float]:
        """Return viewport size in logical screen pixels (matching `ScreenCanvas`, `Widget.rect`, and `HitRegion`)."""
        c = ctx if ctx is not None else self.notebook.ctx
        if hasattr(c, "logical_viewport"):
            lv = c.logical_viewport
            return float(lv[0]), float(lv[1])
        s = max(0.5, float(getattr(c, "ui_scale", 1.0)))
        return float(c.viewport[0]) / s, float(c.viewport[1]) / s

    def open_context_menu(self, node_id: str, screen_x: float, screen_y: float) -> None:
        if node_id not in self.controller.graph:
            return
        node = self.controller.graph.get(node_id)
        items = self._build_context_menu_items(node)
        replace_opts = self._replaceable_named_nodes(node)
        self._ctx_rename_val = node.name
        self._ctx_replace_target = replace_opts[0][0] if replace_opts else ""
        actions_y = 118.0 if replace_opts else 86.0
        vw, vh = self._logical_viewport()
        mw = 326.0
        vis_items = items[:16]
        row_step = 28.0 if len(vis_items) > 10 else 32.0
        mh = actions_y + len(vis_items) * row_step + 8.0
        mx = max(8.0, min(screen_x, vw - mw - 8.0))
        my = max(44.0, min(screen_y, vh - mh - 42.0))
        self._context_menu = {
            "node_id": node_id,
            "items": vis_items,
            "replace_opts": replace_opts,
            "actions_y": actions_y,
            "row_step": row_step,
            "rect": (mx, my, mw, mh),
        }

    def close_context_menu(self) -> None:
        self._context_menu = None

    # --- Audio Playback & Live Overlay ---

    def _active_wasm_voice(self) -> tuple[Node, WasmCartridge] | None:
        """Return `(voice, cartridge)` if the currently chambered Voice is a valid `wasm_synth` cartridge (`SPEC-031`)."""
        v = self._active_voice()
        if v is None or str(v.payload.get("engine_id", "")) != "wasm_synth":
            return None
        cart = self._active_wasm_cartridge(v)
        if cart is None:
            return None
        return v, cart

    def _render_wasm_preview_pcm(
        self,
        voice: Node,
        cart: WasmCartridge,
        raw_notes: Sequence[Mapping[str, Any]],
        *,
        length_bars: float,
        bpm: float,
        bpb: float,
        sample_rate: int,
    ) -> np.ndarray | None:
        """Fast low-latency WASM cartridge preview (`skip_eval=True`) with bounded LRU caching (`SPEC-031`)."""
        eng = self.controller.runner._engines.get("wasm_synth")
        if eng is None or not raw_notes:
            return None
        notes_list = [dict(nt) for nt in raw_notes]
        cache_key = (
            voice.id,
            voice.content_hash,
            cart.wasm_sha256,
            json.dumps(notes_list, sort_keys=True),
            round(float(length_bars), 4),
            round(float(bpm), 4),
            round(float(bpb), 4),
            int(sample_rate),
        )
        cached = self._wasm_preview_cache.get(cache_key)
        if cached is not None:
            return cached
        dp = dict(voice.payload.get("default_params") or {})
        dp["skip_eval"] = True
        req = RenderRequest(
            phrase_notes=notes_list,
            length_bars=float(length_bars),
            beats_per_bar=float(bpb),
            bpm=float(bpm),
            key=self._get_key(),
            voice_name=_display_name(voice),
            voice_role=str(voice.payload.get("role", "instrument")),
            caption="",
            model_ref=cart.id,
            seed=int(self.seed_value),
            sample_rate=int(sample_rate),
            params=dp,
        )
        try:
            res = eng.render(req)
            pcm = ensure_stereo_f32(res.audio)
        except Exception:
            return None
        if len(self._wasm_preview_cache) >= 16:
            self._wasm_preview_cache.pop(next(iter(self._wasm_preview_cache)))
        self._wasm_preview_cache[cache_key] = pcm
        return pcm

    def _audition_wasm_cartridge(self, voice: Node | None = None) -> bool:
        """Render & play a short deterministic test motif directly through the active WASM cartridge (`SPEC-031`)."""
        self._commit_pending_wasm_knobs(voice.id if voice is not None else None)
        v = voice if voice is not None else self._active_voice()
        if v is not None and v.id in self.controller.graph:
            v = self.controller.graph.get(v.id)
        if v is None or str(v.payload.get("engine_id", "")) != "wasm_synth":
            return False
        cart = self._active_wasm_cartridge(v)
        if cart is None or self.audio is None:
            return False
        if cart.drum_map:
            pitches = sorted(int(k) for k in cart.drum_map.keys())
            kick = 36 if 36 in cart.drum_map else pitches[0]
            snare = 38 if 38 in cart.drum_map else (pitches[1] if len(pitches) > 1 else kick)
            hat = 42 if 42 in cart.drum_map else (pitches[2] if len(pitches) > 2 else kick)
            crash = 49 if 49 in cart.drum_map else (pitches[-1] if pitches else kick)
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.5, "pitch": kick, "velocity": 118},
                {"start_beat": 0.0, "dur_beats": 0.25, "pitch": hat, "velocity": 86},
                {"start_beat": 0.5, "dur_beats": 0.25, "pitch": hat, "velocity": 76},
                {"start_beat": 1.0, "dur_beats": 0.5, "pitch": snare, "velocity": 115},
                {"start_beat": 1.0, "dur_beats": 0.25, "pitch": hat, "velocity": 84},
                {"start_beat": 1.5, "dur_beats": 0.25, "pitch": hat, "velocity": 78},
                {"start_beat": 2.0, "dur_beats": 0.5, "pitch": kick, "velocity": 116},
                {"start_beat": 2.5, "dur_beats": 0.5, "pitch": kick, "velocity": 100},
                {"start_beat": 3.0, "dur_beats": 0.75, "pitch": snare, "velocity": 118},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": crash, "velocity": 110},
            ]
            aud_bpm = 116.0
        elif "membrane" in cart.id.lower() or "bass" in cart.id.lower() or "timpani" in _display_name(v).lower():
            motif = [
                {"start_beat": 0.0, "dur_beats": 1.0, "pitch": 48, "velocity": 112},
                {"start_beat": 1.0, "dur_beats": 1.0, "pitch": 43, "velocity": 104},
                {"start_beat": 2.0, "dur_beats": 1.0, "pitch": 48, "velocity": 116},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 55, "velocity": 120},
            ]
            aud_bpm = 112.0
        else:
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.9, "pitch": 60, "velocity": 100},
                {"start_beat": 1.0, "dur_beats": 0.9, "pitch": 64, "velocity": 104},
                {"start_beat": 2.0, "dur_beats": 0.9, "pitch": 67, "velocity": 108},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 72, "velocity": 112},
            ]
            aud_bpm = 124.0
        pcm = self._render_wasm_preview_pcm(
            v, cart, motif, length_bars=1.0, bpm=aud_bpm, bpb=4.0, sample_rate=self.audio.sample_rate
        )
        if pcm is None or len(pcm) == 0:
            return False
        self._warm_track_sig = None
        self.audio.publish_scene(channels=[{"key": "wasm_audition", "audio": pcm, "gain_db": -6.0}], start_frame=0)
        self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
        self.audio.set_loop(0, len(pcm))
        self.audio.seek(0)
        self.audio.advancing = True
        self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
        return True

    def _stage_wasm_slider_change(self, voice_id: str, kw_key: str, val: float, *, ctx: Any | None = None) -> None:
        """Coalesce 60 Hz WASM slider motion in memory (`< 0.01 ms/pixel`, `BUG-042`) and commit atomically on debounce."""
        if self._meter_thread is None:
            self.run_command(format_command("voice.update", voice_id, **{kw_key: val}), ctx=ctx, toast=False)
            return
        with self.controller._lock:
            self._wasm_pending_kwargs.setdefault(voice_id, {})[kw_key] = val
            self._wasm_live_dirty_voice_id = voice_id
            self._wasm_live_dirty_at = time.monotonic()

    def _commit_pending_wasm_knobs(self, voice_id: str | None = None) -> list[str]:
        """Atomically persist any staged WASM slider edits as 1 clean Undo step (`BUG-042`)."""
        with self.controller._lock:
            if voice_id is not None:
                kw = self._wasm_pending_kwargs.pop(voice_id, None)
                items = [(voice_id, kw)] if kw else []
            else:
                items = list(self._wasm_pending_kwargs.items())
                self._wasm_pending_kwargs.clear()
        committed: list[str] = []
        for vid, kw in items:
            if not kw or vid not in self.controller.graph:
                continue
            res = self.run_command(format_command("voice.update", vid, **kw), toast=False)
            if res.ok:
                committed.append(vid)
        return committed

    def _schedule_wasm_live_recompute(self, voice_id: str) -> None:
        """Schedule a 180 ms debounced live WASM preview & auto-recompute update (`SPEC-031`/`BUG-041`)."""
        g = self.controller.graph
        if voice_id not in g:
            return
        vn = g.get(voice_id)
        if vn.kind != "voice" or str(vn.payload.get("engine_id", "")) != "wasm_synth":
            return
        self._wasm_live_dirty_voice_id = voice_id
        self._wasm_live_dirty_at = time.monotonic()

    def flush_wasm_live_recompute(self, *, force: bool = False) -> list[str]:
        """Commit staged WASM sliders, enqueue stale `wasm_synth` takes after debounce, and sync live melody (`SPEC-031`/`BUG-041`/`BUG-042`)."""
        vid = self._wasm_live_dirty_voice_id
        if not vid:
            return []
        if not force and (time.monotonic() - self._wasm_live_dirty_at) < self._wasm_live_debounce_sec:
            return []
        self._wasm_live_dirty_voice_id = None
        # Commit any 60 Hz staged knob drag values into 1 clean atomic `voice.update` before recompute!
        self._commit_pending_wasm_knobs(vid)
        # Clear any re-scheduled dirty flag set by `_commit_pending_wasm_knobs`'s `run_command`
        if self._wasm_live_dirty_voice_id == vid and vid not in self._wasm_pending_kwargs:
            self._wasm_live_dirty_voice_id = None
        targets: list[str] = []
        if self.wasm_live_auto_recompute:
            with self.controller._lock:
                g = self.controller.graph
                if vid in g:
                    vn = g.get(vid)
                    if vn.kind == "voice" and str(vn.payload.get("engine_id", "")) == "wasm_synth":
                        in_use = self.controller.runner.compute_in_use_ids(g)
                        sel_rid = self.selected_realization_id
                        for nid in g.downstream(vid, recursive=False):
                            if nid not in g:
                                continue
                            dn = g.get(nid)
                            if dn.kind != "realization" or not dn.is_derived:
                                continue
                            d_cmd = str(getattr(dn.origin, "command", ""))
                            if not d_cmd.startswith("audio.render.") or d_cmd == "audio.render.guide_synth":
                                continue
                            if not g.is_stale(nid):
                                continue
                            if nid in in_use or bool(g.owner_ids(nid)) or nid == sel_rid:
                                targets.append(nid)
        if targets:
            self._hook_enqueue_nodes(targets)
        # Also apply any debounced live WASM melody preview hot-swap smoothly off the UI thread (`BUG-041`)
        if self.is_playing and self.play_mode == "melody" and self._meter_thread is not None:
            with self.controller._lock:
                self._sync_live_audio_if_needed(verb="voice.update", from_worker=True)
        return targets

    def _stage_fx_slider_change(
        self,
        fx_id: str,
        mod_idx: int,
        param_key: str,
        val: float,
        *,
        ctx: Any | None = None,
    ) -> None:
        """Coalesce 60 Hz Mixer FX slider drags in memory (`BUG-044`) and commit atomically on 180 ms debounce."""
        if self._meter_thread is None:
            self.run_command(
                format_command("fx.set_param", fx_id, idx=mod_idx, key=param_key, value=val),
                ctx=ctx,
                toast=False,
            )
            return
        with self.controller._lock:
            self._fx_pending_edits[(fx_id, int(mod_idx), str(param_key))] = float(val)
            self._fx_dirty_at = time.monotonic()

    def flush_fx_slider_edits(self, *, force: bool = False) -> int:
        """Commit staged Mixer FX slider values after drag release/debounce and smoothly hot-swap live Mix audio."""
        if not self._fx_pending_edits:
            return 0
        if not force:
            if self._mixer_drag is not None and self._mixer_drag.get("kind") == "fx_bar":
                return 0
            if (time.monotonic() - self._fx_dirty_at) < 0.18:
                return 0
        with self.controller._lock:
            items = list(self._fx_pending_edits.items())
            self._fx_pending_edits.clear()
        applied = 0
        for (fid, mi, pkey), val in items:
            if fid not in self.controller.graph:
                continue
            res = self.run_command(
                format_command("fx.set_param", fid, idx=mi, key=pkey, value=val),
                toast=False,
                from_worker=True,
            )
            if res.ok:
                applied += 1
        if applied and self._meter_thread is not None:
            with self.controller._lock:
                self.notebook.push_update()
        return applied

    def _active_melody_live_sig(self) -> tuple[Any, ...] | None:
        phrase = self._active_phrase()
        if phrase is None:
            return None
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None:
            wv, cart = wv_pair
            return (phrase.id, phrase.content_hash, round(float(self._get_bpm()), 4), wv.id, wv.content_hash, cart.wasm_sha256)
        return (phrase.id, phrase.content_hash, round(float(self._get_bpm()), 4))

    def _active_track_live_sig(self) -> tuple[Any, ...] | None:
        track = self._active_track()
        if track is None:
            return None
        g = self.controller.graph
        bpm = round(float(self._get_bpm()), 4)
        clip_shas: list[tuple[Any, ...]] = []
        curve_hashes: list[tuple[Any, ...]] = []
        try:
            flat_clips, flat_autos = self.controller.runner.flatten_track(
                g, track.id, lane_overrides=self._tr_derived_lane_ms
            )
            for fcl in flat_clips:
                src_id = str(fcl.get("realization_id") or "")
                sha = str(g.get(src_id).payload.get("audio_sha256", "")) if (src_id in g and g.get(src_id).kind == "realization") else ""
                clip_shas.append((src_id, sha, round(float(fcl.get("start_beat", 0.0)), 4), str(fcl.get("channel") or ""), round(float(fcl.get("gain_db", 0.0)), 3)))
            for fau in flat_autos:
                curve_hashes.append((
                    str(fau.get("channel") or ""),
                    str(fau.get("param") or ""),
                    round(float(fau.get("start_beat", 0.0)), 4),
                    round(float(fau.get("duration_beats", 4.0)), 4),
                    json.dumps(fau.get("points") or [], sort_keys=True),
                ))
        except Exception:
            for cl in track.payload.get("clips") or ():
                src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                sha = str(g.get(src_id).payload.get("audio_sha256", "")) if (src_id in g and g.get(src_id).kind == "realization") else ""
                clip_shas.append((src_id, sha))
            for au in track.payload.get("automations") or ():
                cnid = str(au.get("curve_node_id") or "")
                ch = g.get(cnid).content_hash if (cnid in g and g.get(cnid).kind == "curve") else ""
                curve_hashes.append((cnid, ch))
        board = self._active_mix_board()
        board_sig: tuple[Any, ...] = ()
        if board is not None:
            ch_sigs: list[tuple[Any, ...]] = []
            for cid in board.payload.get("channel_ids") or ():
                scid = str(cid)
                if scid not in g:
                    continue
                cn = g.get(scid)
                ck = str(cn.payload.get("channel_key") or cn.id)
                fx_id = str(cn.payload.get("fx_chain_node_id") or "")
                fx_h = g.get(fx_id).content_hash if (fx_id and fx_id in g) else json.dumps(cn.payload.get("fx") or [], sort_keys=True)
                sends_sig: list[tuple[Any, ...]] = []
                for sd in cn.payload.get("sends") or ():
                    tgt = str(sd.get("target_channel_id") or "")
                    pre = bool(sd.get("pre_fader", False))
                    lvl_id = str(sd.get("level_node_id") or "")
                    lvl = round(float(g.get(lvl_id).as_decimal()), 4) if (lvl_id in g and g.get(lvl_id).kind == "decimal") else round(float(Decimal(str(sd.get("level", "0")))), 4)
                    sends_sig.append((tgt, pre, lvl))
                ch_sigs.append((scid, ck, fx_h, tuple(sends_sig)))
            m_fx_id = str(board.payload.get("fx_chain_node_id") or "")
            m_fx_h = g.get(m_fx_id).content_hash if (m_fx_id and m_fx_id in g) else ""
            board_sig = (board.id, m_fx_h, tuple(ch_sigs))
        return (track.id, track.content_hash, bpm, tuple(clip_shas), tuple(curve_hashes), board_sig)

    def _push_mixer_controls_to_live_audio(self) -> None:
        """Push current board master + per-channel gain/pan/mute/solo straight to C control block (`< 1 ms`)."""
        if self.audio is None:
            return
        board = self._active_mix_board()
        if board is None:
            return
        g = self.controller.graph
        self.audio.set_master_gain_db(self._channel_gain_db(board))
        for cid in board.payload.get("channel_ids") or ():
            scid = str(cid)
            if scid not in g:
                continue
            cn = g.get(scid)
            ck = str(cn.payload.get("channel_key") or cn.id)
            self.audio.set_channel_gain_db(ck, self._channel_gain_db(cn))
            self.audio.set_channel_pan(ck, self._channel_pan(cn))
            self.audio.set_channel_mute(ck, bool(cn.payload.get("mute", False)))
            self.audio.set_channel_solo(ck, bool(cn.payload.get("solo", False)))

    def _patch_live_transport_overlay(self, *, from_worker: bool = False) -> None:
        ov = self._build_transport_overlay()
        if from_worker:
            self.notebook.push_overlay("live_transport", ov.commands)
        elif hasattr(self.notebook, "ctx"):
            self.notebook.ctx.patch_overlay("live_transport", ov)

    def _sync_live_audio_if_needed(self, *, verb: str = "", from_worker: bool = False) -> None:
        """Keep `LiveAudioEngine` locked to the on-screen phrase/track/take during live preview (`BUG-035`/`BUG-036`/`BUG-045`).

        Heavy audio/FX rebuilds (`track`, `score`, WASM `melody`) are deferred off the UI thread during
        interactive drags or live desktop playback so dragging clips/notes/FX stays `< 16 ms` (`BUG-045`).
        """
        if not self.is_playing or self.audio is None:
            return
        active_drag = bool(self._tr_drag or self._mixer_drag or self._pr_drag or self._score_drag)
        if self.play_mode == "melody":
            sig = self._active_melody_live_sig()
            if sig is not None and sig != self._live_melody_sig:
                if not from_worker and (active_drag or (self._meter_thread is not None and self._active_wasm_voice() is not None)):
                    self._live_audio_sync_dirty = True
                    self._live_audio_sync_at = time.monotonic()
                    return
                same_phrase = self._live_melody_sig is not None and self._live_melody_sig[0] == sig[0]
                self._sync_audio_for_melody(preserve_position=same_phrase)
                self._patch_live_transport_overlay(from_worker=from_worker)
        elif self.play_mode == "track":
            tsig = self._active_track_live_sig()
            if tsig is not None and tsig != self._live_track_sig:
                if not from_worker and (active_drag or self._meter_thread is not None):
                    self._live_audio_sync_dirty = True
                    self._live_audio_sync_at = time.monotonic()
                    return
                same_track = self._live_track_sig is not None and self._live_track_sig[0] == tsig[0]
                self._sync_audio_for_track(preserve_position=same_track)
                self._patch_live_transport_overlay(from_worker=from_worker)
            elif verb in ("history.undo", "history.redo", "node.set", "external.reload"):
                self._push_mixer_controls_to_live_audio()
        elif self.play_mode == "score":
            ssig = self._active_score_live_sig()
            if ssig is not None and ssig != self._live_score_sig:
                if not from_worker and (active_drag or self._meter_thread is not None):
                    self._live_audio_sync_dirty = True
                    self._live_audio_sync_at = time.monotonic()
                    return
                same_score = self._live_score_sig is not None and self._live_score_sig[0] == ssig[0]
                self._sync_audio_for_score(preserve_position=same_score)
                self._patch_live_transport_overlay(from_worker=from_worker)
        elif self.play_mode == "realization":
            if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
                rn = self.controller.graph.get(self.selected_realization_id)
                sha = str(rn.payload.get("audio_sha256", ""))
                rsig = (rn.id, sha)
                if sha and rsig != self._live_realization_sig and self.controller.blob_store.has(sha):
                    pcm, _sr = read_audio_file(self.controller.blob_store.path_for(sha))
                    self.audio.publish_scene(channels=[{"key": "take", "audio": pcm}], start_frame=0)
                    self.audio.set_loop(0, len(pcm))
                    self.audio.seek(0)
                    self._live_realization_sig = rsig
                    self._patch_live_transport_overlay(from_worker=from_worker)

    def flush_live_audio_sync(self, *, force: bool = False) -> bool:
        """Execute any deferred live Track/Score/WASM audio rebuild off the UI thread once drag settles (`BUG-045`)."""
        if not self._live_audio_sync_dirty or not self.is_playing or self.audio is None:
            return False
        if self._live_audio_sync_in_flight:
            return False
        if not force:
            if self._tr_drag is not None or self._mixer_drag is not None or self._pr_drag is not None or self._score_drag is not None:
                return False
            if (time.monotonic() - self._live_audio_sync_at) < 0.06:
                return False
        self._live_audio_sync_dirty = False
        if force or self._meter_thread is None:
            self._sync_live_audio_if_needed(from_worker=True)
            return True

        self._live_audio_sync_in_flight = True

        def _worker() -> None:
            try:
                self._sync_live_audio_if_needed(from_worker=True)
            except Exception:
                pass
            finally:
                self._live_audio_sync_in_flight = False

        threading.Thread(target=_worker, name="super-studio-live-sync", daemon=True).start()
        return True

    def _sync_audio_for_melody(self, *, preserve_position: bool = False) -> None:
        if self.audio is None:
            return
        phrase = self._active_phrase()
        if phrase is None:
            return
        raw_notes = list(phrase.payload.get("notes") or [])
        bpm = float(self._get_bpm())
        length_bars = float(phrase.payload.get("length_bars", 4.0))
        bpb = self._phrase_bpb(phrase)
        loop_sec = length_bars * bpb * 60.0 / max(30.0, bpm)
        loop_frames = max(1, int(round(loop_sec * self.audio.sample_rate)))

        target_frame = 0
        need_seek = not preserve_position
        if preserve_position:
            cur_pos = max(0, int(self.audio.position))
            # Scale frame proportionally when BPM changes so the playhead stays on the exact musical beat
            if self._live_melody_sig is not None and self._live_melody_sig[0] == phrase.id:
                old_bpm = float(self._live_melody_sig[2])
                if old_bpm > 0.0 and abs(old_bpm - bpm) > 1e-4:
                    cur_pos = int(round(cur_pos * (old_bpm / max(30.0, bpm))))
                    need_seek = True
            if cur_pos >= loop_frames:
                cur_pos = cur_pos % loop_frames
                need_seek = True
            target_frame = cur_pos

        # If the chambered Voice is a Gestate WASM cartridge (`SPEC-031`), render live straight through
        # that cartridge (~40-200 ms, cached) so Piano Roll & Step Sequencer play the real instrument!
        wv_pair = self._active_wasm_voice()
        if wv_pair is not None and raw_notes:
            wv, cart = wv_pair
            pcm = self._render_wasm_preview_pcm(
                wv,
                cart,
                raw_notes,
                length_bars=length_bars,
                bpm=bpm,
                bpb=bpb,
                sample_rate=self.audio.sample_rate,
            )
            if pcm is not None and len(pcm) > 0:
                # Apply short 8 ms cosine loop-boundary taper so ringing WASM tails wrap cleanly without clicking (`BUG-041`)
                loop_pcm = np.array(pcm[: max(len(pcm), loop_frames)], dtype=np.float32, copy=True)
                if len(loop_pcm) >= loop_frames and loop_frames > 512:
                    fade_n = min(384, loop_frames // 8)
                    ramp_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n, dtype=np.float32)))
                    loop_pcm[loop_frames - fade_n : loop_frames] *= ramp_out[:, None]
                    fade_in = min(96, loop_frames // 16)
                    ramp_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_in, dtype=np.float32)))
                    loop_pcm[:fade_in] *= ramp_in[:, None]
                self.audio.publish_scene(
                    channels=[{"key": "melody_wasm", "audio": loop_pcm, "gain_db": -6.0}],
                    start_frame=target_frame if need_seek else None,
                )
                self.audio.set_loop(0, loop_frames)
                if need_seek:
                    self.audio.seek(target_frame)
                self._live_melody_sig = (
                    phrase.id,
                    phrase.content_hash,
                    round(bpm, 4),
                    wv.id,
                    wv.content_hash,
                    cart.wasm_sha256,
                )
                return

        # If any note wears composable Note Shells (`slide`, `vibrato`, `tremolo`, `volume`, `swell`, `accent`, `staccato`),
        # render via instant (<15 ms) shell-aware guide synth so Piano Roll Space playback plays exact slides & shells!
        if any(nt.get("shells") for nt in raw_notes):
            g_notes, core_dur = phrase_notes_to_guide_notes(
                raw_notes, bpm=bpm, length_bars=length_bars, beats_per_bar=bpb
            )
            dur = max(loop_sec, core_dur)
            pcm = render_notes_to_guide(
                g_notes, dur, sample_rate=self.audio.sample_rate, sec_per_beat=60.0 / max(30.0, bpm)
            )
            self.audio.publish_scene(
                channels=[{"key": "melody_shells", "audio": pcm}],
                start_frame=target_frame if need_seek else None,
            )
            self.audio.set_loop(0, loop_frames)
            if need_seek:
                self.audio.seek(target_frame)
            self._live_melody_sig = (phrase.id, phrase.content_hash, round(bpm, 4))
            return
        norm_notes = [
            {
                "start_beat": float(nt.get("start_beat", 0.0)),
                "duration_beats": _note_dur(nt),
                "pitch": float(nt.get("pitch", 60)),
                "velocity": float(nt.get("velocity", 96)) / 127.0,
            }
            for nt in raw_notes
        ]
        self.audio.publish_scene(
            notes=norm_notes,
            bpm=bpm,
            start_frame=target_frame if need_seek else None,
        )
        self.audio.set_loop(0, loop_frames)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_melody_sig = (phrase.id, phrase.content_hash, round(bpm, 4))

    def _active_score_live_sig(self) -> tuple[Any, ...] | None:
        sc = self._active_score()
        if sc is None:
            return None
        g = self.controller.graph
        bpm = round(float(self._get_bpm()), 4)
        st_sigs: list[tuple[Any, ...]] = []
        for st in sc.payload.get("staves") or ():
            pid = str(st.get("phrase_id", ""))
            vid = str(st.get("voice_id", ""))
            ph = g.get(pid).content_hash if (pid in g and g.get(pid).kind == "phrase") else ""
            vh = g.get(vid).content_hash if (vid in g and g.get(vid).kind == "voice") else ""
            st_sigs.append((st.get("staff_id"), pid, ph, vid, vh, bool(st.get("mute")), bool(st.get("solo"))))
        return (sc.id, sc.content_hash, bpm, tuple(st_sigs))

    def _sync_audio_for_score(self, *, preserve_position: bool = False) -> bool:
        """Render & publish all active staves of the active `score` node simultaneously (`SPEC-032`)."""
        if self.audio is None:
            return False
        sc_node = self._active_score()
        if sc_node is None:
            return False
        g = self.controller.graph
        staves = list(sc_node.payload.get("staves") or [])
        any_solo = any(bool(s.get("solo")) for s in staves)
        active = [s for s in staves if (bool(s.get("solo")) if any_solo else not bool(s.get("mute")))]
        bpm = float(self._get_bpm())
        ts = self._score_time_sig(sc_node)
        bpb = beats_per_bar(ts)
        total_beats = self._score_total_beats(sc_node)
        loop_sec = total_beats * 60.0 / max(30.0, bpm)
        sr = self.audio.sample_rate
        loop_frames = max(1, int(round(loop_sec * sr)))

        target_frame = 0
        need_seek = not preserve_position
        if preserve_position:
            cur_pos = max(0, int(self.audio.position))
            if self._live_score_sig is not None and self._live_score_sig[0] == sc_node.id:
                old_bpm = float(self._live_score_sig[2])
                if old_bpm > 0.0 and abs(old_bpm - bpm) > 1e-4:
                    cur_pos = int(round(cur_pos * (old_bpm / max(30.0, bpm))))
                    need_seek = True
            if cur_pos >= loop_frames:
                cur_pos = cur_pos % loop_frames
                need_seek = True
            target_frame = cur_pos

        channels: list[dict[str, Any]] = []
        n_act = max(1, len(active))
        gain_trim_db = -3.0 - (3.0 * math.log2(n_act) if n_act > 1 else 0.0)
        carts_by_id = {c.id: c for c in self._get_wasm_cartridges()}

        for idx, st in enumerate(active):
            pid = str(st.get("phrase_id", ""))
            if pid not in g or g.get(pid).kind != "phrase":
                continue
            phrase = g.get(pid)
            raw_notes = list(phrase.payload.get("notes") or [])
            if not raw_notes:
                continue
            p_bars = float(Decimal(str(phrase.payload.get("length_bars", 4))))
            p_bpb = self._phrase_bpb(phrase)
            vid = str(st.get("voice_id", ""))
            voice = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None

            pcm: np.ndarray | None = None
            if voice is not None and str(voice.payload.get("engine_id", "")) == "wasm_synth":
                cart = carts_by_id.get(str(voice.payload.get("model_ref", "")).strip())
                if cart is not None:
                    pcm = self._render_wasm_preview_pcm(
                        voice,
                        cart,
                        raw_notes,
                        length_bars=max(p_bars, total_beats / max(0.25, p_bpb)),
                        bpm=bpm,
                        bpb=p_bpb,
                        sample_rate=sr,
                    )
            if pcm is None:
                g_notes, core_dur = phrase_notes_to_guide_notes(
                    raw_notes, bpm=bpm, length_bars=p_bars, beats_per_bar=p_bpb
                )
                pcm = render_notes_to_guide(
                    g_notes, max(loop_sec, core_dur), sample_rate=sr, sec_per_beat=60.0 / max(30.0, bpm)
                )
            if pcm is not None and len(pcm) > 0:
                buf = ensure_stereo_f32(pcm)
                if len(buf) < loop_frames:
                    padded = np.zeros((loop_frames, 2), dtype=np.float32)
                    padded[: len(buf)] = buf
                    buf = padded
                elif len(buf) > loop_frames:
                    buf = buf[:loop_frames].copy()
                # Subtle stereo spread across staves so vertical harmony breathes
                pan = 0.0 if n_act <= 1 else round(-0.45 + 0.90 * (idx / max(1, n_act - 1)), 2)
                channels.append(
                    {
                        "key": f"score_{st.get('staff_id', idx)}",
                        "audio": buf,
                        "gain_db": gain_trim_db,
                        "pan": pan,
                    }
                )

        if not channels:
            channels = [{"key": "score_silence", "audio": np.zeros((loop_frames, 2), dtype=np.float32), "gain_db": 0.0}]
        self.audio.publish_scene(channels=channels, start_frame=target_frame if need_seek else None)
        self.audio.set_loop(0, loop_frames)
        if need_seek:
            self.audio.seek(target_frame)
        self._live_score_sig = self._active_score_live_sig()
        return True

    def _sync_audio_for_track(self, *, preserve_position: bool = False) -> bool:
        """Publish all Track clips onto Gestate `LiveAudioEngine` channels with FX chains, Sends & live Mixer settings."""
        if self.audio is None:
            return False
        track = self._active_track()
        if track is None:
            return False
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
            for cid in board.payload.get("channel_ids") or ():
                if str(cid) in g:
                    cn = g.get(str(cid))
                    ch_nodes_by_id[cn.id] = cn
                    ck = str(cn.payload.get("channel_key") or cn.id)
                    ch_nodes_by_key[ck] = cn

        # Flatten nested tracks recursively (matching offline `render_track_against_mixer` 1:1!)
        try:
            flat_clips, flat_autos = self.controller.runner.flatten_track(
                g, track.id, lane_overrides=self._tr_derived_lane_ms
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

        # Accumulate flattened realization clips per channel key (honoring trim, clip gain & lead-in alignment)
        ch_bufs: dict[str, np.ndarray] = {}
        ch_clip_sigs: dict[str, list[tuple[Any, ...]]] = {}
        max_end_frame = total_frames
        for cl in flat_clips:
            src_id = str(cl.get("realization_id") or "")
            if src_id not in g:
                continue
            src = g.get(src_id)
            if src.kind != "realization":
                continue
            sha = str(src.payload.get("audio_sha256", ""))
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
            trim_start_s = float(cl.get("trim_start_sec", 0.0) or 0.0)
            trim_start = max(0, int(round(trim_start_s * sr)))
            raw_te = cl.get("trim_end_sec")
            trim_end = int(round(float(raw_te) * sr)) if raw_te is not None else len(pcm)
            seg = pcm[trim_start : min(len(pcm), max(trim_start, trim_end))].copy()
            if len(seg) == 0:
                continue
            clip_gdb = float(cl.get("gain_db", 0.0) or 0.0)
            if abs(clip_gdb) > 1e-6:
                seg = (seg.astype(np.float64) * (10.0 ** (clip_gdb / 20.0))).astype(np.float32)
            # Match offline bounce (`engine/runner.py::_accumulate_clips`): smooth half-cosine
            # clip edge micro-fades prevent clicks on takes starting/ending at non-zero amplitude (`BUG-055`)
            clip_tail_s = float(Decimal(str(src.payload.get("tail_sec", "0"))))
            fade_in_s = float(cl["fade_in_sec"]) if cl.get("fade_in_sec") is not None else 0.008
            if cl.get("fade_out_sec") is not None:
                fade_out_s = float(cl["fade_out_sec"])
            elif clip_tail_s > 0.05 and raw_te is None:
                fade_out_s = min(0.25, clip_tail_s * 0.45)
            elif raw_te is not None:
                fade_out_s = 0.060
            else:
                fade_out_s = 0.025
            fade_in_n = min(int(round(fade_in_s * sr)), len(seg) // 2)
            fade_out_n = min(int(round(fade_out_s * sr)), len(seg) // 2)
            if fade_in_n > 1:
                t_in = np.linspace(0.0, np.pi, fade_in_n, dtype=np.float32)
                seg[:fade_in_n] *= (0.5 * (1.0 - np.cos(t_in)))[:, None]
            if fade_out_n > 1:
                t_out = np.linspace(0.0, np.pi, fade_out_n, dtype=np.float32)
                seg[-fade_out_n:] *= (0.5 * (1.0 + np.cos(t_out)))[:, None]
            lead_in_s = float(Decimal(str(src.payload.get("lead_in_sec", "0"))))
            eff_lead = max(0.0, lead_in_s - trim_start_s)
            start_s = float(cl.get("start_beat", 0.0) or 0.0) * sec_per_beat - eff_lead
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
            ch_clip_sigs.setdefault(ck, []).append((sha, start_f, len(seg), round(clip_gdb, 3)))

        if not ch_bufs:
            if preserve_position:
                cur_pos = max(0, int(self.audio.position)) % max(1, total_frames)
                self.audio.publish_scene(channels=[], notes=[], start_frame=cur_pos)
                self.audio.set_loop(0, max(1, total_frames))
                self.audio.seek(cur_pos)
                self._live_track_sig = self._active_track_live_sig()
                return True
            return False

        # Run each channel's FX chain in parallel across threads (native C + NumPy release the GIL, `BUG-038`)
        # so live playback matches offline WAV export (WYSIWYG), while live gain/pan/mute/solo stay <10 ms in C!
        proc_bufs: dict[str, np.ndarray] = {}
        fx_jobs: list[tuple[str, np.ndarray, list[dict[str, Any]], dict[str, np.ndarray], tuple[Any, ...]]] = []
        ch_fx_json: dict[str, str] = {}
        for ck, raw_buf in ch_bufs.items():
            cn = ch_nodes_by_key.get(ck)
            mods = self._channel_fx_modules(cn)
            fx_json = json.dumps(mods, sort_keys=True) if mods else ""
            ch_fx_json[ck] = fx_json
            if mods:
                sc_bufs: dict[str, np.ndarray] = {}
                sc_sig_parts: list[tuple[str, str]] = []
                for mod in mods:
                    if not mod.get("enabled", True):
                        continue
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
                fx_key = (
                    "ch",
                    ck,
                    tuple(ch_clip_sigs.get(ck, ())),
                    fx_json,
                    tuple(sc_sig_parts),
                    sr,
                )
                cached = self._live_fx_cache.get(fx_key)
                if cached is not None:
                    proc_bufs[ck] = cached
                    max_end_frame = max(max_end_frame, len(cached))
                else:
                    fx_jobs.append((ck, raw_buf, mods, sc_bufs, fx_key))
            else:
                proc_bufs[ck] = raw_buf
                max_end_frame = max(max_end_frame, len(raw_buf))

        if len(fx_jobs) == 1:
            ck, raw_buf, mods, sc_bufs, fx_key = fx_jobs[0]
            p_buf, _ = process_fx_chain(raw_buf, sr, mods, extend_tail=True, sidechain_buffers=sc_bufs)
            if len(self._live_fx_cache) >= 48:
                self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
            self._live_fx_cache[fx_key] = p_buf
            proc_bufs[ck] = p_buf
            max_end_frame = max(max_end_frame, len(p_buf))
        elif len(fx_jobs) > 1:
            def _run_ch_fx(job: tuple[str, np.ndarray, list[dict[str, Any]], dict[str, np.ndarray], tuple[Any, ...]]) -> tuple[str, tuple[Any, ...], np.ndarray]:
                j_ck, j_raw, j_mods, j_sc, j_key = job
                j_out, _ = process_fx_chain(j_raw, sr, j_mods, extend_tail=True, sidechain_buffers=j_sc)
                return j_ck, j_key, j_out

            with ThreadPoolExecutor(max_workers=min(8, len(fx_jobs))) as pool:
                for j_ck, j_key, j_out in pool.map(_run_ch_fx, fx_jobs):
                    if len(self._live_fx_cache) >= 48:
                        self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                    self._live_fx_cache[j_key] = j_out
                    proc_bufs[j_ck] = j_out
                    max_end_frame = max(max_end_frame, len(j_out))

        # Plan channel Sends (check `send_key` in `_live_fx_cache` BEFORE allocating `post_sig`/`raw_send`!)
        send_plans: dict[str, list[tuple[str, bool, float, float, float, tuple[Any, ...]]]] = {}
        for ck in ch_bufs:
            cn = ch_nodes_by_key.get(ck)
            if cn is None or bool(cn.payload.get("mute", False)):
                continue
            sends = cn.payload.get("sends")
            if not isinstance(sends, list) or not sends:
                continue
            base_db = self._channel_gain_db(cn)
            base_pan = self._channel_pan(cn)
            fx_json = ch_fx_json.get(ck, "")
            clip_sig_t = tuple(ch_clip_sigs.get(ck, ()))
            for s in sends:
                tgt_id = str(s.get("target_channel_id") or "")
                if not tgt_id or tgt_id not in ch_nodes_by_id:
                    continue
                lvl_nid = s.get("level_node_id")
                if lvl_nid and str(lvl_nid) in g and g.get(str(lvl_nid)).kind == "decimal":
                    lvl = float(g.get(str(lvl_nid)).as_decimal())
                else:
                    lvl = float(Decimal(str(s.get("level", "0"))))
                if lvl <= 1e-4:
                    continue
                pre = bool(s.get("pre_fader"))
                if pre:
                    s_sig = (ck, clip_sig_t, fx_json, "pre", round(lvl, 4))
                else:
                    s_sig = (ck, clip_sig_t, fx_json, round(base_db, 2), round(base_pan, 3), round(lvl, 4))
                send_plans.setdefault(tgt_id, []).append((ck, pre, base_db, base_pan, lvl, s_sig))

        # Render Send-return channels (e.g. `ch_room`) through their own FX chain and expose as live channels
        for tgt_id, plan_items in send_plans.items():
            tgt_cn = ch_nodes_by_id.get(tgt_id)
            if tgt_cn is None or not plan_items:
                continue
            tgt_ck = str(tgt_cn.payload.get("channel_key") or tgt_cn.id)
            if tgt_ck in proc_bufs:
                continue
            tgt_mods = self._channel_fx_modules(tgt_cn)
            send_key = (
                "send",
                tgt_id,
                tuple(sig for _, _, _, _, _, sig in plan_items),
                json.dumps(tgt_mods, sort_keys=True),
                sr,
            )
            cached_send = self._live_fx_cache.get(send_key)
            if cached_send is not None:
                s_proc = cached_send
            else:
                s_len = max(len(proc_bufs[ck]) for ck, _, _, _, _, _ in plan_items)
                raw_send = np.zeros((s_len, 2), dtype=np.float32)
                for ck, pre, base_db, base_pan, lvl, _ in plan_items:
                    p_buf = proc_bufs[ck]
                    src_sig = p_buf if pre else apply_gain_and_pan(p_buf, base_db, base_pan)
                    raw_send[: len(src_sig)] += src_sig * np.float32(lvl)
                if tgt_mods:
                    s_proc, _ = process_fx_chain(raw_send, sr, tgt_mods, extend_tail=True)
                else:
                    s_proc = raw_send
                if len(self._live_fx_cache) >= 48:
                    self._live_fx_cache.pop(next(iter(self._live_fx_cache)))
                self._live_fx_cache[send_key] = s_proc
            proc_bufs[tgt_ck] = s_proc
            max_end_frame = max(max_end_frame, len(s_proc))

        # Include linear/creative Master Bus FX (`eq3`, `room`, `delay`, `drive`, `stereo_width`, `wasm_fx`) in live preview (`BUG-044`)
        master_live_mods: list[dict[str, Any]] = []
        if board is not None:
            for mm in self._channel_fx_modules(board):
                mt = str(mm.get("type", "")).lower()
                if bool(mm.get("enabled", True)) and mt in ("eq3", "room", "delay", "drive", "stereo_width", "wasm_fx"):
                    master_live_mods.append(mm)
        if master_live_mods:
            m_fx_json = json.dumps(master_live_mods, sort_keys=True)
            for ck in list(proc_bufs.keys()):
                m_key = ("master_fx", ck, tuple(ch_clip_sigs.get(ck, ())), ch_fx_json.get(ck, ""), m_fx_json, sr)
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

        # Collect flattened per-channel & master automation curves (`SPEC-018` + nested tracks!) for live Gestate playback
        auto_segs: dict[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] = {}
        for au in flat_autos:
            pts = list(au.get("points") or ())
            if not pts:
                continue
            key = (str(au.get("channel") or "master").strip().lower(), str(au.get("param") or "gain_db").strip().lower())
            auto_segs.setdefault(key, []).append(
                (float(au.get("start_beat", 0.0)), float(au.get("duration_beats", 4.0)), pts)
            )

        master_gain_segs = auto_segs.get(("master", "gain_db"), [])
        master_auto_mult: np.ndarray | None = None
        if master_gain_segs:
            m_base_db = self._channel_gain_db(board) if board is not None else 0.0
            m_db = evaluate_automation_samples(
                master_gain_segs,
                num_samples=max_end_frame,
                sample_rate=sr,
                bpm=bpm,
                lead_in_sec=0.0,
                default_value=m_base_db,
            )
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
                c_db = evaluate_automation_samples(
                    ch_g_segs,
                    num_samples=len(buf),
                    sample_rate=sr,
                    bpm=bpm,
                    lead_in_sec=0.0,
                    default_value=base_db,
                )
                ag_arr = np.power(10.0, (c_db - base_db) / 20.0).astype(np.float32)
            if master_auto_mult is not None:
                m_slice = master_auto_mult[: len(buf)]
                ag_arr = m_slice if ag_arr is None else (ag_arr * m_slice).astype(np.float32)

            ap_arr: np.ndarray | None = None
            ch_p_segs = auto_segs.get((ck_low, "pan"), [])
            if ch_p_segs:
                c_pan = evaluate_automation_samples(
                    ch_p_segs,
                    num_samples=len(buf),
                    sample_rate=sr,
                    bpm=bpm,
                    lead_in_sec=0.0,
                    default_value=base_pan,
                )
                ap_arr = (c_pan - base_pan).astype(np.float32)

            ch_entry: dict[str, Any] = {
                "key": ck,
                "audio": buf,
                "gain_db": base_db,
                "pan": base_pan,
                "muted": bool(cn.payload.get("mute", False)) if cn is not None else False,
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
        if preserve_position:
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
        self.audio.set_loop(loop_f0, loop_f1)
        if need_seek:
            self.audio.seek(target_frame)
        sig = self._active_track_live_sig()
        self._live_track_sig = sig
        self._warm_track_sig = sig
        return True

    def _start_track_playback_worker(self, req_seq: int) -> None:
        """Prepare a cold multi-channel Track scene off the UI thread so Play shows `⏳ Loading` instantly (`BUG-038`)."""
        try:
            if req_seq != self._play_req_seq:
                return
            ok = self._sync_audio_for_track()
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
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=(not ok))
                    self.audio.seek(0)
                    self.audio.advancing = True
                    self.audio.playing = True
                self._play_loading = False
                self.is_playing = True
                self.status_message = "Playing"
                self.notebook.shell_policy = self._policy_for_view(self.view_mode)
                self.notebook.push_overlay("live_transport", self._build_transport_overlay().commands)
                self.notebook.push_update()
        except Exception as exc:
            with self.controller._lock:
                if req_seq == self._play_req_seq:
                    self._play_loading = False
                    self.is_playing = False
                    self.status_message = f"Play error: {str(exc)[:32]}"
                    self.notebook.push_toast(f"Playback failed: {exc}")
                    self.notebook.push_update()

    def _start_playback(self, *, mode: str = "melody") -> None:
        self._play_req_seq += 1
        req_seq = self._play_req_seq
        self._play_loading = False
        self.play_mode = mode
        self._live_melody_sig = None
        self._live_track_sig = None
        self._live_score_sig = None
        self._live_realization_sig = None
        if self.audio is not None:
            if mode == "track":
                tsig = self._active_track_live_sig()
                # Fast-path (< 1 ms): track scene is already warm in Gestate C memory!
                if tsig is not None and self._warm_track_sig == tsig:
                    self._push_mixer_controls_to_live_audio()
                    self.audio.set_transport_gates(mix_enabled=True, notes_enabled=False)
                    self.audio.seek(0)
                    self.audio.advancing = True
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
                        args=(req_seq,),
                        name="super-studio-track-play-prep",
                        daemon=True,
                    ).start()
                    return
                if not self._sync_audio_for_track():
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
            elif mode == "score":
                self._warm_track_sig = None
                if not self._sync_audio_for_score():
                    self._sync_audio_for_melody()
            elif mode == "realization" and self.selected_realization_id:
                self._warm_track_sig = None
                rn = self.controller.graph.get(self.selected_realization_id)
                sha = str(rn.payload.get("audio_sha256", ""))
                if sha and self.controller.blob_store.has(sha):
                    wav_path = self.controller.blob_store.path_for(sha)
                    pcm, _sr = read_audio_file(wav_path)
                    self.audio.publish_scene(channels=[{"key": "take", "audio": pcm}], start_frame=0)
                    self.audio.set_loop(0, len(pcm))
                    self._live_realization_sig = (rn.id, sha)
                else:
                    self._sync_audio_for_melody()
            else:
                self._warm_track_sig = None
                self._sync_audio_for_melody()
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=(mode == "melody"))
            self.audio.seek(0)
            self.audio.advancing = True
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
            pcm, _sr = read_audio_file(p)
            self.audio.publish_scene(channels=[{"key": "voice_ref", "audio": pcm}], start_frame=0)
            self.audio.set_transport_gates(mix_enabled=True, notes_enabled=True)
            self.audio.set_loop(0, len(pcm))
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
        self.play_mode = "realization"
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())
        return True

    def _hydrate_voice_designer_from_voice(self, voice: Node | None) -> None:
        lib = list_voice_library()
        if lib:
            if not self._vd_source_a:
                self._vd_source_a = lib[0][0]
            if not self._vd_source_b:
                self._vd_source_b = lib[min(1, len(lib) - 1)][0]
        if voice is None:
            return
        dp = dict(voice.payload.get("default_params") or {})
        vd = dp.get("voice_design")
        if isinstance(vd, Mapping):
            self._vd_mode = str(vd.get("mode", self._vd_mode))
            if vd.get("source_a"):
                self._vd_source_a = str(vd["source_a"])
            if vd.get("source_b"):
                self._vd_source_b = str(vd["source_b"])
            self._vd_morph = float(vd.get("morph", self._vd_morph))
            self._vd_formant = float(vd.get("formant_shift", self._vd_formant))
            self._vd_pitch = float(vd.get("pitch_bias", self._vd_pitch))
            self._vd_breath = float(vd.get("breathiness", self._vd_breath))
            self._vd_grit = float(vd.get("grit", self._vd_grit))
            self._vd_bright = float(vd.get("brightness", self._vd_bright))
            self._vd_nasal = float(vd.get("nasality", self._vd_nasal))
            self._vd_warmth = float(vd.get("warmth", self._vd_warmth))
            self._vd_vib = float(vd.get("vibrato_depth", self._vd_vib))

    def toggle_playback(self, *, mode: str = "melody", force_stop_any: bool = False) -> None:
        if self._play_loading:
            self.run_command("transport.stop", toast=False)
            return
        if self.is_playing:
            if force_stop_any or self.play_mode == mode:
                self.run_command("transport.stop", toast=False)
            else:
                # Clicking a mode-specific Play button (`▶ Track`, `▶ Score`) while a different mode
                # is playing switches straight into that mode instead of eating the click (`BUG-043`)!
                self.run_command(format_command("transport.play", mode), toast=False)
        else:
            self.run_command(format_command("transport.play", mode), toast=False)

    def stop_playback(self) -> None:
        self._play_req_seq += 1
        self._play_loading = False
        was_track = self.play_mode == "track" and self._live_track_sig is not None
        self.is_playing = False
        self._live_melody_sig = None
        self._live_track_sig = None
        self._live_score_sig = None
        self._live_realization_sig = None
        if self.audio is not None:
            self.audio.advancing = False
            self.audio.seek(0)
            if was_track:
                # Gate stem & note playback cleanly in C (< 1 us) while keeping the warm Track scene ready!
                self.audio.set_transport_gates(mix_enabled=False, notes_enabled=False)
            else:
                self._warm_track_sig = None
                self.audio.publish_scene(channels=[], notes=[], start_frame=0)
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", [])

    def step_playback_headless(self, frames: int = 12000) -> dict[str, Any]:
        """Advance `LiveAudioEngine` deterministically in headless tests and return meter snapshot."""
        if self.audio is None:
            return {"position_sec": 0.0, "master_peak": 0.0}
        _ = self.audio.fill(frames)
        return self.audio.poll_meters()

    def _build_transport_overlay(self, meters: Mapping[str, Any] | None = None) -> Any:
        ov = self.gesso.ScreenCanvas()
        if not self.is_playing:
            return ov
        m = dict(meters) if meters is not None else (self.audio.poll_meters() if self.audio else {})
        pos_sec = float(m.get("position_sec", 0.0))
        peak = max(0.0, min(1.0, float(m.get("master_peak", 0.0))))
        bpm = self._get_bpm()
        beat = pos_sec * bpm / 60.0

        # BUG-026 fix: scope vertical cyan playhead strictly to the active timeline editor!
        focal = self._focal_node()
        if self.view_mode == "lab" and self._lab_board_out is not None:
            bout = self._lab_board_out
            hx = bout.grid_x + (beat - bout.left_beat) * bout.px_per_beat
            if bout.grid_x <= hx <= bout.grid_x + bout.grid_w:
                ov.rounded_rect(
                    hx - 1.5,
                    bout.grid_y,
                    3.0,
                    bout.grid_h,
                    fill=self.gesso.Color.from_hex(0x22D3EE),
                )
        elif self.view_mode == "editor" and focal is not None:
            if focal.kind == "phrase":
                if self.phrase_view_mode == "steps":
                    gx, gy, gw, gh = self._step_grid_rect
                    ts = self._phrase_time_sig(focal)
                    bpb = beats_per_bar(ts)
                    n_steps = steps_per_bar(ts)
                    cur_bar = int(beat // max(0.25, bpb))
                    if cur_bar == self.step_bar_idx and gw > 16.0:
                        step_idx = int((beat - cur_bar * bpb) / 0.25)
                        if 0 <= step_idx < n_steps:
                            cw_step = gw / float(n_steps)
                            ov.rounded_rect(
                                gx + step_idx * cw_step + 1.0,
                                gy,
                                max(4.0, cw_step - 2.0),
                                gh,
                                corner_radius=4.0,
                                fill=self.gesso.Color(34, 211, 238, 42),
                                border_width=1.5,
                                border_color=self.gesso.Color.from_hex(0x22D3EE),
                            )
                elif self.phrase_view_mode == "score" and self._phrase_score_out is not None:
                    px, py, pw, ph = self._pr_rect
                    sout = self._phrase_score_out
                    hx = sout.beat_to_x(beat)
                    if sout.measure_x0 <= hx <= sout.measure_x0 + sout.measure_w:
                        ov.rounded_rect(
                            hx - 1.5,
                            py + PR_HEADER_H,
                            3.0,
                            max(40.0, ph - PR_HEADER_H - PR_HSCROLL_H - 18.0),
                            fill=self.gesso.Color.from_hex(0x22D3EE),
                        )
                else:
                    px, py, pw, ph = self._pr_rect
                    grid_x = px + KEY_RAIL_W
                    grid_w = max(40.0, pw - KEY_RAIL_W)
                    hx = grid_x + (beat - self.pr_left_beat) * self.pr_px_per_beat
                    if grid_x <= hx <= grid_x + grid_w:
                        ov.rounded_rect(
                            hx - 1.5,
                            py + PR_HEADER_H + PR_RULER_H,
                            3.0,
                            self._pr_grid_h(),
                            fill=self.gesso.Color.from_hex(0x22D3EE),
                        )
            elif focal.kind == "score":
                sx, sy, sw, sh = self._sc_rect
                mx0 = self._sc_shared_measure_x0
                mw = self._sc_shared_measure_w
                hx = mx0 + (beat - self.sc_left_beat) * self.sc_px_per_beat
                if mx0 <= hx <= mx0 + mw:
                    ov.rounded_rect(
                        hx - 1.5,
                        sy + 2.0,
                        3.0,
                        max(40.0, sh - SC_HSCROLL_H - 4.0),
                        fill=self.gesso.Color.from_hex(0x22D3EE),
                    )
            elif focal.kind == "track":
                tx, ty, tw, th = self._tr_rect
                grid_x = tx + TR_LANE_W
                grid_w = max(40.0, tw - TR_LANE_W)
                hx = grid_x + (beat - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= hx <= grid_x + grid_w:
                    ov.rounded_rect(
                        hx - 1.5,
                        ty + TR_HEADER_H,
                        3.0,
                        max(40.0, th - TR_HEADER_H - TR_HSCROLL_H),
                        fill=self.gesso.Color.from_hex(0x22D3EE),
                    )
            elif focal.kind in ("mix_board", "mix_channel", "fx_chain"):
                ch_peaks = m.get("channel_peaks") or {}
                for ch_key, (mx, my, mw, mh) in self._mixer_meter_rects.items():
                    if ch_key == "__master__":
                        lv = peak
                    else:
                        pair = ch_peaks.get(ch_key)
                        lv = max(float(pair[0]), float(pair[1])) if isinstance(pair, (list, tuple)) and len(pair) >= 2 else 0.0
                    lv = max(0.0, min(1.0, lv))
                    if lv > 0.005:
                        fh = max(2.0, (mh - 2.0) * lv)
                        ov.rounded_rect(
                            mx + 1.0, my + mh - 1.0 - fh, max(2.0, mw - 2.0), fh, corner_radius=2.0,
                            fill=self.gesso.Color.from_hex(0xEF4444 if lv > 0.92 else 0x22C55E),
                        )

        vw, _vh = self._logical_viewport()
        meter_x = min(vw - 296.0, 816.0)
        ov.rounded_rect(
            meter_x, 15.0, 74.0, 14.0, corner_radius=4.0,
            fill=self.gesso.Color.from_hex(0x0F172A),
            border_width=1.0,
            border_color=self.gesso.Color.from_hex(0x334155),
        )
        fill_w = max(2.0, 70.0 * peak)
        ov.rounded_rect(
            meter_x + 2.0, 17.0, fill_w, 10.0, corner_radius=3.0,
            fill=self.gesso.Color.from_hex(0xEF4444 if peak > 0.92 else 0x22C55E),
        )
        return ov

    def _build_render_overlay(self, now: float | None = None) -> Any:
        """Animated live progress bar & elapsed timer shown while an async render is running."""
        ov = self.gesso.ScreenCanvas()
        if not self.render_busy:
            return ov
        C = self.gesso.Color
        t = time.monotonic() if now is None else float(now)
        elapsed = max(0.0, t - self._render_started_at)
        phase = (elapsed * 0.55) % 1.0
        vw, _vh = self._logical_viewport()

        # 1. Persistent Topbar animated rendering pill (cleanly to the right of `● Rec` at x=812..886!)
        pill_x = 894.0
        pill_w = max(136.0, min(230.0, vw - pill_x - 216.0))
        ov.rounded_rect(
            pill_x, 11.0, pill_w, 28.0, corner_radius=6.0,
            fill=C.from_hex(0x1E1535), border_width=1.2, border_color=C.from_hex(0xA855F7),
        )
        # Animated sweeping progress bar inside bottom of pill
        bar_w = max(24.0, (pill_w - 12.0) * 0.34)
        bar_x = pill_x + 6.0 + (pill_w - 12.0 - bar_w) * (0.5 - 0.5 * math.cos(phase * 2.0 * math.pi))
        ov.rounded_rect(
            bar_x, 33.0, bar_w, 3.0, corner_radius=2.0,
            fill=C.from_hex(0x38BDF8),
        )
        desc = self._render_job_desc[:12]
        with self._q_lock:
            q_rem = len(self._queued_node_ids)
        q_suf = f" +{q_rem}q" if q_rem > 0 else ""
        ov.text(
            pill_x + 7.0, 16.0,
            f"RENDER {elapsed:.1f}s · {desc}{q_suf}",
            font_size=9.5, mono=True, bold=True, color=C.from_hex(0xE9D5FF),
        )

        # 2. Editor Take Bar sweeping progress bar ONLY when Phrase Editor is open (`BUG-026`)
        focal = self._focal_node()
        if self.view_mode == "editor" and focal is not None and focal.kind == "phrase":
            px, py, pw, ph = self._pr_rect
            bar_y = py + ph + 6.0
            ov.rounded_rect(
                px + 2.0, bar_y + 27.0, pw - 4.0, 4.0, corner_radius=2.0,
                fill=C.from_hex(0x1E293B),
            )
            sweep_w = max(60.0, (pw - 8.0) * 0.28)
            sweep_x = px + 4.0 + (pw - 8.0 - sweep_w) * (0.5 - 0.5 * math.cos(phase * 2.0 * math.pi))
            ov.rounded_rect(
                sweep_x, bar_y + 27.0, sweep_w, 4.0, corner_radius=2.0,
                fill=C.from_hex(0xA855F7),
            )
        return ov

    # --- Background Serialized Render Worker (Trap T06) ---

    def enqueue_render(self, *, engine_id: str | None = None, async_mode: bool = True) -> None:
        self._commit_pending_wasm_knobs()
        phrase = self._active_phrase()
        voice = self._active_voice()
        if phrase is None or voice is None:
            self.notebook.ctx.toast("Select a phrase and voice first")
            return
        seed_node = self._ensure_seed_node()
        self.run_command(
            format_command(
                "render.run",
                phrase.id,
                voice.id,
                seed=int(seed_node.as_decimal()),
                seed_node_id=seed_node.id,
                engine=engine_id,
                **({"async": True} if async_mode else {}),
            )
        )

    def _render_worker_loop(self) -> None:
        while True:
            job = self._render_queue.get()
            if job is None:
                return
            if job.get("kind") == "recompute_node":
                self._execute_node_job(str(job["node_id"]))
            else:
                self._execute_render_job(job, push=True)

    def _execute_node_job(self, node_id: str) -> None:
        with self._q_lock:
            if node_id in self._queued_node_ids:
                self._queued_node_ids.remove(node_id)
            self._rendering_node_id = node_id
            self._q_idle_ev.clear()
            rem = len(self._queued_node_ids)
        with self.controller._lock:
            node = self.controller.graph.get(node_id) if node_id in self.controller.graph else None
            desc = _display_name(node) if node is not None else node_id
        self._render_started_at = time.monotonic()
        self._render_job_desc = desc
        self.render_status = f"Rendering {desc}..." + (f" (+{rem} queued)" if rem else "")
        self._sync_shell_policy()
        self.notebook.push_overlay("live_render", self._build_render_overlay().commands)
        self._push_notebook_update()

        try:
            res = self.controller.execute_async_recompute_node(node_id)
            self._anchor_cache_key = None
            if not res.get("deleted") and res.get("node"):
                node_d = res["node"]
                self._last_render_error = None
                stale_note = " (edited mid-render → STALE)" if res.get("stale_after_commit") else ""
                if self.selected_realization_id == node_id:
                    self.render_status = "Ready" if not stale_note else "Stale (re-edited)"
                with self.controller._lock:
                    self._sync_live_audio_if_needed(from_worker=True)
                self.notebook.push_toast(f"Ready: {node_d.get('label') or node_d['id']}{stale_note}")
        except Exception as exc:
            msg = f"Render failed ({desc}): {exc}"
            self.render_status = f"Error: {str(exc)[:48]}"
            self._last_render_error = msg
            self.notebook.push_toast(msg)
        finally:
            with self._q_lock:
                if self._rendering_node_id == node_id:
                    self._rendering_node_id = None
                still_busy = bool(self._queued_node_ids)
                if not still_busy:
                    self._q_idle_ev.set()
            if not still_busy:
                if self.render_status.startswith(("Rendering", "Queued")):
                    self.render_status = "Ready"
                self._sync_shell_policy()
                self.notebook.push_overlay("live_render", [])
            else:
                self.notebook.push_overlay("live_render", self._build_render_overlay().commands)
            self._push_notebook_update()

    def _execute_render_job(self, job: dict[str, Any], *, push: bool) -> None:
        try:
            res = self.controller.command_render(job)
            self._hook_rendered(res)
            node_d = res["node"]
            hit = " (anchored)" if res.get("cache_hit") else ""
            self._last_render_error = None
            if push:
                self.notebook.push_toast(f"Ready: {node_d.get('label') or node_d['id']}{hit}")
                self._push_notebook_update()
            else:
                self.notebook.ctx.toast(f"Ready: {node_d.get('label') or node_d['id']}{hit}")
        except Exception as exc:
            msg = f"Render failed: {exc}"
            self.render_status = f"Error: {str(exc)[:48]}"
            self._last_render_error = msg
            if push:
                self.notebook.push_toast(msg)
                self._push_notebook_update()
            else:
                self.notebook.ctx.toast(msg)
        finally:
            self._sync_shell_policy()
            if not self.render_busy:
                if push:
                    self.notebook.push_overlay("live_render", [])
                else:
                    self.notebook.ctx.patch_overlay("live_render", [])

    # --- Piano Roll Coordinate Mapping ---

    def _pr_geometry(self, vw: float, vh: float) -> tuple[float, float, float, float]:
        cx, cw = self._content_bounds(vw)
        right_w = max(296.0, min(360.0, cw * 0.31))
        pr_x = cx
        pr_y = 124.0
        pr_w = max(320.0, cw - right_w - 12.0)
        pr_h = max(230.0, vh - pr_y - 84.0)
        self._pr_rect = (pr_x, pr_y, pr_w, pr_h)
        return self._pr_rect

    def _pr_grid_h(self) -> float:
        _px, _py, _pw, ph = self._pr_rect
        return max(40.0, ph - PR_HEADER_H - PR_RULER_H - PR_HSCROLL_H)

    @staticmethod
    def _phrase_time_sig(phrase: Node | None) -> str:
        if phrase is None:
            return "4/4"
        return str(phrase.payload.get("time_sig") or "4/4")

    def _phrase_bpb(self, phrase: Node | None) -> float:
        return beats_per_bar(self._phrase_time_sig(phrase))

    def _pr_total_beats(self) -> float:
        phrase = self._active_phrase()
        length_bars = float(phrase.payload.get("length_bars", 4.0)) if phrase else 4.0
        bpb = self._phrase_bpb(phrase)
        total = max(bpb, length_bars * bpb)
        if phrase is not None:
            for nt in phrase.payload.get("notes") or []:
                end_b = float(nt.get("start_beat", 0.0)) + _note_dur(nt)
                if end_b > total:
                    total = math.ceil(end_b / bpb) * bpb
        return total

    def _pr_visible_beats(self) -> float:
        _px, _py, pw, _ph = self._pr_rect
        grid_w = max(40.0, pw - KEY_RAIL_W)
        return grid_w / max(12.0, self.pr_px_per_beat)

    def _pr_max_left_beat(self) -> float:
        return max(0.0, self._pr_total_beats() - self._pr_visible_beats())

    def _set_pr_left_beat(self, val: float) -> None:
        self.pr_left_beat = max(0.0, min(self._pr_max_left_beat(), float(val)))

    def _hscroll_from_local_x(self, lx: float) -> None:
        _px, _py, pw, _ph = self._pr_rect
        grid_w = max(40.0, pw - KEY_RAIL_W)
        total_beats = self._pr_total_beats()
        vis_beats = self._pr_visible_beats()
        max_left = max(0.0, total_beats - vis_beats)
        if max_left <= 1e-6:
            self.pr_left_beat = 0.0
            return
        frac_w = min(1.0, vis_beats / max(0.01, total_beats))
        thumb_w = max(28.0, (grid_w - 4.0) * frac_w)
        max_travel = max(1.0, (grid_w - 4.0) - thumb_w)
        ratio = max(0.0, min(1.0, (lx - 2.0 - thumb_w * 0.5) / max_travel))
        self.pr_left_beat = ratio * max_left

    def _local_to_beat_pitch(self, lx: float, ly: float) -> tuple[float, int]:
        """Map `piano_roll` hit-region local coords (`ly=0` at top of pitch row 0) to `(beat, pitch)`."""
        row_h = max(12.0, self._pr_grid_h() / VISIBLE_PITCH_ROWS)
        beat = max(0.0, self.pr_left_beat + (lx - KEY_RAIL_W) / max(12.0, self.pr_px_per_beat))
        row_idx = int(math.floor(ly / row_h))
        pitch = max(MIN_PITCH, min(MAX_PITCH, self.pr_top_pitch - row_idx))
        return beat, pitch

    def _active_rhythm_grid(self, phrase: Node | None = None) -> dict[str, Any] | None:
        """Return canonical per-phrase hierarchical rhythm grid (`SPEC-041`), or `None` when default."""
        p = phrase if phrase is not None else self._active_phrase()
        if p is None:
            return None
        raw = p.metadata.get("rhythm_grid")
        if not raw or not isinstance(raw, Mapping):
            return None
        try:
            g = normalize_rhythm_grid(raw)
            return None if is_default_grid(g) else g
        except Exception:
            return None

    def _active_drum_map(self) -> dict[int, str]:
        """Return short drum labels `{midi: name}` when the active Voice uses a drum WASM cartridge (`SPEC-041`)."""
        wv = self._active_wasm_voice()
        if wv is None:
            return {}
        _v, cart = wv
        raw_dm = getattr(cart, "drum_map", None)
        if not isinstance(raw_dm, Mapping) or not raw_dm:
            return {}
        short_aliases = {
            "Closed Hat": "ClHat",
            "Open Hat": "OpHat",
            "Mid Tom": "Tom",
            "Tambourine": "Tamb",
        }
        out: dict[int, str] = {}
        for k, val in raw_dm.items():
            try:
                mp = int(k)
            except (TypeError, ValueError):
                continue
            lbl = str(val).strip()
            out[mp] = short_aliases.get(lbl, lbl[:6])
        return out

    def _snap(self, beat: float, phrase: Node | None = None) -> float:
        p = phrase if phrase is not None else self._active_phrase()
        rg = self._active_rhythm_grid(p)
        if rg is not None and p is not None:
            ts = self._phrase_time_sig(p)
            bpb = beats_per_bar(ts)
            tb = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb)
            return snap_beat_to_grid(rg, beat, total_beats=tb, beats_per_bar=bpb, mode="nearest")
        s = max(0.0625, self.snap_beats)
        return max(0.0, round(beat / s) * s)

    def _cell_dur(self, beat: float, phrase: Node | None = None) -> float:
        p = phrase if phrase is not None else self._active_phrase()
        rg = self._active_rhythm_grid(p)
        if rg is not None and p is not None:
            ts = self._phrase_time_sig(p)
            bpb = beats_per_bar(ts)
            tb = max(bpb, float(p.payload.get("length_bars", 4.0)) * bpb)
            return round(max(0.0625, cell_at_beat(rg, beat, total_beats=tb, beats_per_bar=bpb).dur), 4)
        return max(self.snap_beats, 0.5)

    def _slide_handle_coords(
        self, nt: Mapping[str, Any], row_h: float, grid_h: float
    ) -> tuple[tuple[float, float], tuple[float, float], float, float, float] | None:
        """Return `((hin_x, hin_y), (hout_x, hout_y), kin_x, kout_x, mid_y)` in local Piano Roll coords if note wears `slide`."""
        sl = find_note_shell(nt.get("shells"), "slide")
        if sl is None:
            return None
        pitch = int(nt.get("pitch", 60))
        row = self.pr_top_pitch - pitch
        if not (0 <= row < VISIBLE_PITCH_ROWS):
            return None
        nx = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
        nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
        mid_y = row * row_h + row_h * 0.5
        in_st = float(sl.get("in_st", 0.0))
        out_st = float(sl.get("out_st", 0.0))
        in_b = max(0.0, float(sl.get("in_beats", 0.25)))
        out_b = max(0.0, float(sl.get("out_beats", 0.25)))
        hin_x = nx + 2.0
        hin_y = max(5.0, min(grid_h - 5.0, mid_y - in_st * row_h))
        hout_x = nx + nw - 2.0
        hout_y = max(5.0, min(grid_h - 5.0, mid_y - out_st * row_h))
        kin_x = min(nx + nw * 0.82, nx + max(4.0, in_b * self.pr_px_per_beat))
        kout_x = max(nx + nw * 0.18, nx + nw - max(4.0, out_b * self.pr_px_per_beat))
        return (hin_x, hin_y), (hout_x, hout_y), kin_x, kout_x, mid_y

    def _hit_test_note(
        self, notes: list[dict[str, Any]], lx: float, ly: float
    ) -> tuple[int, str] | None:
        grid_h = self._pr_grid_h()
        row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
        # Pass 1 (zero collision on plain notes!): check slide handles ONLY on notes wearing `slide` shell
        # Check selected notes first so focused slide handles always win when notes are close.
        order = sorted(
            range(len(notes) - 1, -1, -1),
            key=lambda i: (0 if i in self.selected_note_indices else 1),
        )
        for idx in order:
            coords = self._slide_handle_coords(notes[idx], row_h, grid_h)
            if coords is None:
                continue
            (hin_x, hin_y), (hout_x, hout_y), _, _, _ = coords
            if hin_x >= KEY_RAIL_W - 6.0 and math.hypot(lx - hin_x, ly - hin_y) <= 9.5:
                return idx, "slide_in"
            if hout_x >= KEY_RAIL_W - 6.0 and math.hypot(lx - hout_x, ly - hout_y) <= 9.5:
                return idx, "slide_out"

        # Pass 2: normal note rectangles (move / right-edge resize)
        for idx in range(len(notes) - 1, -1, -1):
            nt = notes[idx]
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            ny = row * row_h
            nx = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx + nw < KEY_RAIL_W:
                continue
            if nx <= lx <= nx + nw and ny <= ly <= ny + row_h:
                mode = "resize" if (nx + nw - lx) <= min(12.0, nw * 0.35) else "move"
                return idx, mode
        return None

    # --- Event Wiring (100% CommandBus-Driven) ---

    def _wire_notebook_handlers(self) -> None:
        nb = self.notebook

        @nb.on_change("mode_tabs")
        def _on_mode_tabs(ctx: Any) -> None:
            val = str(ctx.value("mode_tabs"))
            if val in ("canvas", "lineage"):
                self.run_command("view.lineage", ctx=ctx, toast=False)
            elif val == "lab":
                self.run_command("view.lab", ctx=ctx, toast=False)
            elif val == "editor":
                focal = self._focal_node() or self._active_phrase()
                if focal is not None:
                    self.run_command(format_command("view.focus", focal.id, open_editor=True), ctx=ctx, toast=False)

        self._wire_phrase_lab_handlers(nb)

        @nb.on_click("btn_toggle_outliner")
        def _on_toggle_outliner(ctx: Any) -> None:
            self.run_command("view.toggle_outliner", ctx=ctx, toast=False)

        @nb.on_click("btn_outliner_hidden")
        def _on_outliner_hidden(ctx: Any) -> None:
            self.run_command("view.toggle_hidden", ctx=ctx, toast=False)

        @nb.on_change("outliner_search_in")
        def _on_outliner_search(ctx: Any, ev: dict[str, Any]) -> None:
            self._outliner_search = str(ev.get("value", ""))
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_search_clr")
        def _on_outliner_search_clr(ctx: Any) -> None:
            self._outliner_search = ""
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_takes_only")
        def _on_outliner_takes_only(ctx: Any) -> None:
            self._outliner_only_takes = not self._outliner_only_takes
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_unplaced")
        def _on_outliner_unplaced(ctx: Any) -> None:
            self._outliner_only_unplaced = not self._outliner_only_unplaced
            if self._outliner_only_unplaced:
                self._outliner_only_takes = True
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_outliner_sort")
        def _on_outliner_sort(ctx: Any) -> None:
            self._outliner_newest_first = not self._outliner_newest_first
            self._outliner_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_project_bundle")
        def _on_project_bundle(ctx: Any) -> None:
            self.run_command("project.bundle", ctx=ctx)

        @nb.on_change("chk_lineage_all")
        def _on_toggle_lineage_all(ctx: Any) -> None:
            self.lineage_show_all = bool(ctx.value("chk_lineage_all"))

        @nb.on_click("btn_back_canvas")
        def _on_back_canvas(ctx: Any) -> None:
            self.run_command("view.lineage", ctx=ctx, toast=False)

        @nb.on_click("btn_back_editor")
        def _on_back_editor(ctx: Any) -> None:
            focal = self._focal_node() or self._active_phrase()
            if focal is not None:
                self.run_command(format_command("view.focus", focal.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("bpm_input")
        def _on_bpm_change(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            raw = str(ev.get("value", "")).strip()
            if not raw:
                return
            self.run_command(format_command("node.set", "#project.bpm", raw), ctx=ctx)

        @nb.on_change("top_key_sel")
        def _on_top_key_sel(ctx: Any) -> None:
            val = str(ctx.value("top_key_sel")).strip()
            if not val or val == self._get_key():
                return
            kn = self._key_node()
            if kn is not None and not kn.is_editable:
                # Rebind `#project.key` to a fresh editable copy so 1-click key changes always work after `key.detect`
                res = self.run_command(format_command("node.thaw", kn.id), ctx=ctx, toast=False)
                new_id = str((res.data or {}).get("node", {}).get("id") or "")
                if new_id:
                    self.run_command(format_command("tag.bind", "project.key", new_id), ctx=ctx, toast=False)
            self.run_command(format_command("node.set", "#project.key", val), ctx=ctx)

        @nb.on_click("btn_play")
        def _on_btn_play(_ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind in ("track", "mix_board", "mix_channel", "fx_chain"):
                mode = "track"
            elif focal is not None and focal.kind == "score":
                mode = "score"
            elif focal is not None and focal.kind == "realization":
                mode = "realization"
            else:
                mode = "melody"
            self.toggle_playback(mode=mode, force_stop_any=True)

        @nb.on_click("btn_rec_video")
        def _on_btn_rec_video(ctx: Any) -> None:
            self.toggle_video_recording(ctx=ctx)

        @nb.on_click("btn_play_score")
        def _on_btn_play_score(_ctx: Any) -> None:
            self.toggle_playback(mode="score")

        @nb.on_click("btn_play_track")
        def _on_btn_play_track(_ctx: Any) -> None:
            self.toggle_playback(mode="track")

        @nb.on_click("btn_play_take")
        def _on_btn_play_take(_ctx: Any) -> None:
            self.toggle_playback(mode="realization")

        @nb.on_click("btn_undo")
        def _on_undo(ctx: Any) -> None:
            self.run_command("history.undo", ctx=ctx)

        @nb.on_click("btn_redo")
        def _on_redo(ctx: Any) -> None:
            self.run_command("history.redo", ctx=ctx)

        @nb.on_click("btn_toggle_log")
        def _on_toggle_log(_ctx: Any) -> None:
            self.show_transcript = not self.show_transcript

        @nb.on_click("btn_toggle_help")
        def _on_toggle_help(_ctx: Any) -> None:
            self._context_menu = None
            self.show_compose = False
            self.show_voice_designer = False
            if self.show_song_info:
                self._flush_song_info_drafts()
                self.show_song_info = False
            self.show_help = not self.show_help

        @nb.on_click("btn_close_help")
        def _on_close_help(_ctx: Any) -> None:
            self.show_help = False

        @nb.on_click("btn_toggle_song_info")
        def _on_toggle_song_info(_ctx: Any) -> None:
            self._context_menu = None
            self.show_compose = False
            self.show_voice_designer = False
            self.show_help = False
            if self.show_song_info:
                self._flush_song_info_drafts()
                self.show_song_info = False
            else:
                self._load_song_info_drafts()
                self.show_song_info = True

        @nb.on_click("btn_close_song_info")
        def _on_close_song_info(_ctx: Any) -> None:
            self._flush_song_info_drafts()
            self.show_song_info = False

        @nb.on_click("btn_song_info_save")
        def _on_song_info_save(ctx: Any) -> None:
            self._flush_song_info_drafts(ctx=ctx, toast=True)
            self.show_song_info = False

        @nb.on_click("btn_song_notes_open_dag")
        def _on_song_notes_open_dag(ctx: Any) -> None:
            self._flush_song_info_drafts(ctx=ctx, toast=False)
            self.show_song_info = False
            g = self.controller.graph
            n_notes = self._resolve_optional_tag("project.notes") or self._resolve_optional_tag("project.title")
            if n_notes is None:
                self.run_command(format_command("project.set_notes", ""), ctx=ctx, toast=False)
                n_notes = self._resolve_optional_tag("project.notes")
            if n_notes is not None:
                self.run_command(format_command("view.focus", n_notes.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("song_title_in")
        def _on_song_title_in(ctx: Any, ev: dict[str, Any]) -> None:
            self._song_title_draft = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._flush_song_info_drafts(ctx=ctx, toast=True)

        @nb.on_change("song_notes_in")
        def _on_song_notes_in(ctx: Any, ev: dict[str, Any]) -> None:
            self._song_notes_draft = str(ev.get("value", ""))
            if ev.get("submitted"):
                self._flush_song_info_drafts(ctx=ctx, toast=False)

        # Parametric Voice Sample Synthesizer & Timbre Designer (`SPEC-021` / `WRK-024`)
        def _toggle_voice_designer(_ctx: Any) -> None:
            self._context_menu = None
            self.show_help = False
            self.show_compose = False
            self.show_voice_designer = not self.show_voice_designer
            if self.show_voice_designer:
                self._hydrate_voice_designer_from_voice(self._active_voice())

        nb.on_click("btn_open_voice_designer")(_toggle_voice_designer)
        nb.on_click("btn_open_voice_designer_ref")(_toggle_voice_designer)

        def _on_close_vd(_ctx: Any) -> None:
            self.show_voice_designer = False

        nb.on_click("btn_close_voice_designer")(_on_close_vd)
        nb.on_click("btn_close_voice_designer_ok")(_on_close_vd)

        @nb.on_change("vd_mode_tabs")
        def _on_vd_mode(ctx: Any) -> None:
            self._vd_mode = str(ctx.value("vd_mode_tabs"))

        @nb.on_change("vd_source_a")
        def _on_vd_src_a(ctx: Any) -> None:
            self._vd_source_a = str(ctx.value("vd_source_a"))

        @nb.on_change("vd_source_b")
        def _on_vd_src_b(ctx: Any) -> None:
            self._vd_source_b = str(ctx.value("vd_source_b"))

        @nb.on_change("vd_formant")
        def _on_vd_formant(ctx: Any) -> None:
            self._vd_formant = round(float(ctx.value("vd_formant")), 2)

        @nb.on_change("vd_pitch")
        def _on_vd_pitch(ctx: Any) -> None:
            self._vd_pitch = round(float(ctx.value("vd_pitch")), 2)

        @nb.on_change("vd_breath")
        def _on_vd_breath(ctx: Any) -> None:
            self._vd_breath = round(float(ctx.value("vd_breath")), 2)

        @nb.on_change("vd_grit")
        def _on_vd_grit(ctx: Any) -> None:
            self._vd_grit = round(float(ctx.value("vd_grit")), 2)

        @nb.on_change("vd_bright")
        def _on_vd_bright(ctx: Any) -> None:
            self._vd_bright = round(float(ctx.value("vd_bright")), 2)

        @nb.on_change("vd_warmth")
        def _on_vd_warmth(ctx: Any) -> None:
            self._vd_warmth = round(float(ctx.value("vd_warmth")), 2)

        @nb.on_change("vd_nasal")
        def _on_vd_nasal(ctx: Any) -> None:
            self._vd_nasal = round(float(ctx.value("vd_nasal")), 2)

        @nb.on_change("vd_morph")
        def _on_vd_morph(ctx: Any) -> None:
            self._vd_morph = round(float(ctx.value("vd_morph")), 2)

        @nb.on_change("vd_vib")
        def _on_vd_vib(ctx: Any) -> None:
            self._vd_vib = round(float(ctx.value("vd_vib")), 1)

        for _pk in VOICE_DESIGNER_PRESETS:
            def _make_preset_cb(pk: str) -> Any:
                def _cb(_ctx: Any) -> None:
                    pr = VOICE_DESIGNER_PRESETS[pk]
                    self._vd_formant = float(pr["formant_shift"])
                    self._vd_pitch = float(pr["pitch_bias"])
                    self._vd_breath = float(pr["breathiness"])
                    self._vd_grit = float(pr["grit"])
                    self._vd_bright = float(pr["brightness"])
                    self._vd_nasal = float(pr["nasality"])
                    self._vd_warmth = float(pr["warmth"])
                    self._vd_vib = float(pr["vibrato_depth"])
                    self.status_message = f"Preset: {pk}"
                return _cb
            nb.on_click(f"btn_vd_preset_{_pk}")(_make_preset_cb(_pk))

        @nb.on_click("btn_vd_synth")
        def _on_vd_synth(ctx: Any) -> None:
            voice = self._active_voice()
            if voice is None:
                return
            kw: dict[str, Any] = {
                "mode": self._vd_mode,
                "formant": self._vd_formant,
                "pitch": self._vd_pitch,
                "breath": self._vd_breath,
                "grit": self._vd_grit,
                "bright": self._vd_bright,
                "nasal": self._vd_nasal,
                "warmth": self._vd_warmth,
                "vib": self._vd_vib,
                "seed": self.seed_value,
            }
            if self._vd_mode in ("sculpt", "morph"):
                kw["source_a"] = self._vd_source_a
            if self._vd_mode == "morph":
                kw["source_b"] = self._vd_source_b
                kw["morph"] = self._vd_morph
            res = self.run_command(format_command("voice.design", voice.id, **kw), ctx=ctx)
            if res.ok and res.data.get("node"):
                nd = res.data["node"]
                m = (nd.get("payload") or {}).get("metrics") or {}
                c_hz = float(m.get("spectral_centroid_hz", 0.0))
                dur = float((nd.get("payload") or {}).get("duration_sec", 0.0))
                self._vd_last_info = f"Synthesized {nd['id']} ({dur:.1f}s · centroid {c_hz:.0f} Hz)"
                self._voice_ref_node_id = voice.id
                self._voice_ref_buf = str(res.data.get("audio_path", ""))

        def _audition_active_voice_ref(_ctx: Any) -> None:
            voice = self._active_voice()
            if voice is None:
                return
            ref = str(voice.payload.get("reference_audio_path") or "").strip()
            if ref:
                self._audition_audio_path(ref)
            else:
                self.status_message = "No ref audio on voice yet"

        nb.on_click("btn_vd_audition")(_audition_active_voice_ref)
        nb.on_click("btn_audition_voice_ref")(_audition_active_voice_ref)

        # Composable Procedural Phrase Modal (`SPEC-020` / `WRK-016`)
        @nb.on_click("btn_open_compose")
        def _on_open_compose(_ctx: Any) -> None:
            self._context_menu = None
            self.show_help = False
            self.show_compose = not self.show_compose

        @nb.on_change("phrase_view_tabs")
        def _on_phrase_view_tabs(ctx: Any) -> None:
            mode = str(ctx.value("phrase_view_tabs")).strip().lower()
            if mode in ("piano", "steps", "score"):
                self.phrase_view_mode = mode
                self._context_menu = None

        @nb.on_change("phrase_score_clef_sel")
        def _on_phrase_score_clef(ctx: Any) -> None:
            cl = str(ctx.value("phrase_score_clef_sel")).strip().lower()
            if cl in VALID_CLEFS:
                self.phrase_score_clef = cl

        @nb.on_change("phrase_score_dur_sel")
        def _on_phrase_score_dur(ctx: Any) -> None:
            try:
                self.score_note_dur = max(0.25, min(4.0, float(ctx.value("phrase_score_dur_sel"))))
            except (TypeError, ValueError):
                pass

        @nb.on_click("btn_phrase_score_dot")
        def _on_phrase_score_dot(_ctx: Any) -> None:
            self.score_note_dotted = not self.score_note_dotted

        # --- Multi-Stave Partituuri (`score`) Editor Widget Handlers (`SPEC-032`) ---

        @nb.on_change("score_ed_sel")
        def _on_score_ed_sel(ctx: Any) -> None:
            sid = str(ctx.value("score_ed_sel"))
            if sid and sid in self.controller.graph:
                self._sc_selected_staff_id = None
                self.run_command(format_command("view.focus", sid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("score_rename")
        def _on_score_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            sc_node = self._active_score()
            new_n = str(ev.get("value", "")).strip()
            if sc_node is not None and new_n and new_n != _display_name(sc_node):
                self.run_command(format_command("node.rename", sc_node.id, new_n), ctx=ctx)

        @nb.on_click("btn_new_score")
        def _on_new_score(ctx: Any) -> None:
            ph = self._active_phrase()
            vc = self._active_voice()
            self._sc_selected_staff_id = None
            self.run_command(
                format_command(
                    "score.create",
                    name=f"Score {len(self._scores()) + 1}",
                    phrase=(ph.id if ph else None),
                    voice=(vc.id if vc else None),
                    clef="auto",
                ),
                ctx=ctx,
            )

        @nb.on_change("score_key_sel")
        def _on_score_key_sel(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                self.run_command(format_command("score.set_key", sc_node.id, str(ctx.value("score_key_sel"))), ctx=ctx, toast=False)

        @nb.on_change("score_meter_sel")
        def _on_score_meter_sel(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                self.run_command(format_command("score.set_meter", sc_node.id, str(ctx.value("score_meter_sel"))), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_bars_dec")
        def _on_sc_bars_dec(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                cur = int(round(float(Decimal(str(sc_node.payload.get("length_bars", 4))))))
                self.run_command(format_command("score.set_bars", sc_node.id, max(1, cur - 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_bars_inc")
        def _on_sc_bars_inc(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is not None and sc_node.is_editable:
                cur = int(round(float(Decimal(str(sc_node.payload.get("length_bars", 4))))))
                self.run_command(format_command("score.set_bars", sc_node.id, min(128, cur + 1)), ctx=ctx, toast=False)

        @nb.on_change("score_dur_sel")
        def _on_score_dur_sel(ctx: Any) -> None:
            try:
                self.score_note_dur = max(0.25, min(4.0, float(ctx.value("score_dur_sel"))))
            except (TypeError, ValueError):
                pass

        @nb.on_click("btn_sc_dot")
        def _on_sc_dot(_ctx: Any) -> None:
            self.score_note_dotted = not self.score_note_dotted

        @nb.on_click("btn_sc_zoom_out")
        def _on_sc_zoom_out(_ctx: Any) -> None:
            self.sc_px_per_beat = max(SC_ZOOM_MIN, round(self.sc_px_per_beat * 0.85, 1))
            self._set_sc_left_beat(self.sc_left_beat)

        @nb.on_click("btn_sc_zoom_in")
        def _on_sc_zoom_in(_ctx: Any) -> None:
            self.sc_px_per_beat = min(SC_ZOOM_MAX, round(self.sc_px_per_beat * 1.18, 1))
            self._set_sc_left_beat(self.sc_left_beat)

        @nb.on_click("btn_sc_add_staff")
        def _on_sc_add_staff(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is None or not sc_node.is_editable:
                return
            staves = list(sc_node.payload.get("staves") or [])
            used_p = {str(s.get("phrase_id", "")) for s in staves}
            used_v = {str(s.get("voice_id", "")) for s in staves}
            phrases = self._phrases()
            voices = self._voices()
            if not phrases:
                ctx.toast("Create a Phrase first")
                return
            # Prefer next unused phrase; if all phrases used, reuse active phrase on next voice (multi-instrument doubling!)
            pick_p = next((p for p in phrases if p.id not in used_p), self._active_phrase() or phrases[0])
            pick_v = next((v for v in voices if v.id not in used_v), self._active_voice() or (voices[0] if voices else None))
            res = self.run_command(
                format_command(
                    "score.add_staff",
                    sc_node.id,
                    phrase=pick_p.id,
                    voice=(pick_v.id if pick_v else None),
                    clef="auto",
                ),
                ctx=ctx,
            )
            if res.ok and res.data.get("staff_id"):
                self._sc_selected_staff_id = str(res.data["staff_id"])

        @nb.on_change("sc_staff_phrase_sel")
        def _on_sc_staff_phrase(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            pid = str(ctx.value("sc_staff_phrase_sel"))
            if sc_node is not None and sc_node.is_editable and sid and pid:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, phrase=pid), ctx=ctx, toast=False)

        @nb.on_change("sc_staff_voice_sel")
        def _on_sc_staff_voice(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            vid = str(ctx.value("sc_staff_voice_sel"))
            if sc_node is not None and sc_node.is_editable and sid:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, voice=vid), ctx=ctx, toast=False)

        @nb.on_change("sc_staff_clef_sel")
        def _on_sc_staff_clef(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            cl = str(ctx.value("sc_staff_clef_sel")).strip().lower()
            if sc_node is not None and sc_node.is_editable and sid and cl in VALID_CLEFS:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, clef=cl), ctx=ctx, toast=False)

        @nb.on_change("sc_staff_channel_sel")
        def _on_sc_staff_channel(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            ch_val = str(ctx.value("sc_staff_channel_sel")).strip()
            if sc_node is not None and sc_node.is_editable and sid:
                self.run_command(format_command("score.update_staff", sc_node.id, sid, channel=ch_val), ctx=ctx, toast=False)

        @nb.on_click("btn_sc_thaw_staff")
        def _on_sc_thaw_staff(ctx: Any) -> None:
            sc_node = self._active_score()
            sid = self._sc_selected_staff_id
            if sc_node is None or not sid:
                return
            st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
            if st is None:
                return
            pid = str(st.get("phrase_id", ""))
            if pid in self.controller.graph and self.controller.graph.get(pid).is_derived:
                res = self.run_command(format_command("node.thaw", pid), ctx=ctx)
                if res.ok and res.data.get("node_id"):
                    self.run_command(
                        format_command("score.update_staff", sc_node.id, sid, phrase=str(res.data["node_id"])),
                        ctx=ctx,
                        toast=False,
                    )

        @nb.on_click("btn_score_to_track")
        def _on_score_to_track(ctx: Any) -> None:
            sc_node = self._active_score()
            if sc_node is None:
                return
            if self.is_playing and self.play_mode == "score":
                self.stop_playback()
            self.run_command(
                format_command("score.to_track", sc_node.id, seed=self.seed_value, **{"async": True}),
                ctx=ctx,
            )

        @nb.on_click("btn_tr_open_source_score")
        def _on_tr_open_source_score(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None:
                return
            src_sc = self._track_source_score_id(tr)
            if src_sc and src_sc in self.controller.graph:
                self.run_command(format_command("view.focus", src_sc, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_recompute")
        def _on_tr_recompute(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_derived:
                self.run_command(format_command("node.recompute", tr.id, **{"async": True}), ctx=ctx)

        @nb.on_click("btn_tr_thaw")
        def _on_tr_thaw(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and not tr.is_editable:
                self.run_command(format_command("node.thaw", tr.id), ctx=ctx)

        @nb.on_change("step_lane_tabs")
        def _on_step_lane_tabs(ctx: Any) -> None:
            lm = str(ctx.value("step_lane_tabs")).strip().lower()
            if lm in ("kit", "scale"):
                self.step_lane_mode = lm

        @nb.on_click("btn_step_bar_prev")
        def _on_step_bar_prev(_ctx: Any) -> None:
            self.step_bar_idx = max(0, self.step_bar_idx - 1)

        @nb.on_click("btn_step_bar_next")
        def _on_step_bar_next(_ctx: Any) -> None:
            p = self._active_phrase()
            max_bars = max(1, int(math.ceil(float(p.payload.get("length_bars", 4.0))))) if p else 4
            self.step_bar_idx = min(max_bars - 1, self.step_bar_idx + 1)

        @nb.on_click("btn_step_oct_down")
        def _on_step_oct_down(_ctx: Any) -> None:
            self.step_scale_octave = max(2, self.step_scale_octave - 1)

        @nb.on_click("btn_step_oct_up")
        def _on_step_oct_up(_ctx: Any) -> None:
            self.step_scale_octave = min(6, self.step_scale_octave + 1)

        @nb.on_click("btn_close_compose")
        def _on_close_compose(_ctx: Any) -> None:
            self.show_compose = False

        @nb.on_change("compose_chords_in")
        def _on_comp_chords(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_chords = str(ev.get("value", ""))

        @nb.on_change("compose_voicing_sel")
        def _on_comp_voicing(ctx: Any) -> None:
            self._comp_voicing = str(ctx.value("compose_voicing_sel"))

        @nb.on_change("compose_euc_k")
        def _on_comp_k(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_euc_k = str(ev.get("value", ""))

        @nb.on_change("compose_euc_n")
        def _on_comp_n(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_euc_n = str(ev.get("value", ""))

        @nb.on_change("compose_euc_rot")
        def _on_comp_rot(_ctx: Any, ev: dict[str, Any]) -> None:
            self._comp_euc_rot = str(ev.get("value", ""))

        @nb.on_change("compose_euc_step")
        def _on_comp_step(ctx: Any) -> None:
            self._comp_euc_step = str(ctx.value("compose_euc_step"))

        @nb.on_change("compose_arp_pat")
        def _on_comp_arp_pat(ctx: Any) -> None:
            self._comp_arp_pat = str(ctx.value("compose_arp_pat"))

        @nb.on_change("compose_arp_rate")
        def _on_comp_arp_rate(ctx: Any) -> None:
            self._comp_arp_rate = str(ctx.value("compose_arp_rate"))

        @nb.on_change("compose_arp_oct")
        def _on_comp_arp_oct(ctx: Any) -> None:
            self._comp_arp_oct = str(ctx.value("compose_arp_oct"))

        @nb.on_change("compose_harm_deg")
        def _on_comp_harm_deg(ctx: Any) -> None:
            self._comp_harm_deg = str(ctx.value("compose_harm_deg"))

        @nb.on_change("compose_partner_sel")
        def _on_comp_partner(ctx: Any) -> None:
            self._comp_partner_id = str(ctx.value("compose_partner_sel"))

        @nb.on_change("compose_rhythm_mode")
        def _on_comp_rmode(ctx: Any) -> None:
            self._comp_rhythm_mode = str(ctx.value("compose_rhythm_mode"))

        @nb.on_click("btn_gen_chords")
        def _on_gen_chords(ctx: Any) -> None:
            prog = self._comp_chords.strip() or "Am | F | C | G"
            res = self.run_command(
                format_command("phrase.chords", prog, bars="auto", voicing=self._comp_voicing),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_gen_euclid")
        def _on_gen_euclid(ctx: Any) -> None:
            try:
                k_val = int(self._comp_euc_k.strip() or "5")
                n_val = int(self._comp_euc_n.strip() or "8")
                rot_val = int(self._comp_euc_rot.strip() or "0")
                step_val = float(self._comp_euc_step or "0.5")
            except ValueError:
                self.status_message = "k, n, rot must be integers"
                return
            res = self.run_command(
                format_command("phrase.euclidean", k_val, n_val, rot=rot_val, step=step_val, bars=1),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_arp")
        def _on_do_arp(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(
                format_command(
                    "phrase.arpeggiate",
                    phrase.id,
                    pattern=self._comp_arp_pat,
                    rate=float(self._comp_arp_rate or "0.25"),
                    octaves=int(self._comp_arp_oct or "1"),
                ),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_harm_layer")
        def _on_do_harm_layer(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(
                format_command("phrase.harmonize", phrase.id, degree=int(self._comp_harm_deg or "3"), include_source=True),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_harm_only")
        def _on_do_harm_only(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(
                format_command("phrase.harmonize", phrase.id, degree=int(self._comp_harm_deg or "3"), include_source=False),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_humanize")
        def _on_do_humanize(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(format_command("phrase.humanize", phrase.id, timing=0.02, vel=10), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_repeat")
        def _on_do_repeat(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.run_command(format_command("phrase.repeat", phrase.id, times=2), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_merge")
        def _on_do_merge(ctx: Any) -> None:
            phrase = self._active_phrase()
            partner = self._comp_partner_id
            if phrase is None or not partner or partner not in self.controller.graph:
                return
            res = self.run_command(format_command("phrase.merge", phrase.id, partner), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_apply_rhythm")
        def _on_do_apply_rhythm(ctx: Any) -> None:
            phrase = self._active_phrase()
            partner = self._comp_partner_id
            if phrase is None or not partner or partner not in self.controller.graph:
                return
            res = self.run_command(
                format_command("phrase.apply_rhythm", phrase.id, partner, mode=self._comp_rhythm_mode),
                ctx=ctx,
            )
            if res.ok:
                self.show_compose = False

        @nb.on_click("btn_do_concat")
        def _on_do_concat(ctx: Any) -> None:
            phrase = self._active_phrase()
            partner = self._comp_partner_id
            if phrase is None or not partner or partner not in self.controller.graph:
                return
            res = self.run_command(format_command("phrase.concat", phrase.id, partner), ctx=ctx)
            if res.ok:
                self.show_compose = False

        @nb.on_change("cmd_bar")
        def _on_cmd_bar(ctx: Any, ev: dict[str, Any]) -> None:
            self._cmd_input = str(ev.get("value", ""))
            if ev.get("submitted") and self._cmd_input.strip():
                line = self._cmd_input.strip()
                self._cmd_input = ""
                self.run_command(line, ctx=ctx)

        @nb.on_click("btn_cmd_run")
        def _on_cmd_run(ctx: Any) -> None:
            line = self._cmd_input.strip()
            if line:
                self._cmd_input = ""
                self.run_command(line, ctx=ctx)

        # Piano Roll explicit zoom buttons (`SPEC-015` §4.4)
        @nb.on_click("btn_pr_zoom_out")
        def _on_pr_zoom_out(ctx: Any) -> None:
            new_z = max(PR_ZOOM_MIN, round(self.pr_px_per_beat * 0.8))
            self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_zoom_in")
        def _on_pr_zoom_in(ctx: Any) -> None:
            new_z = min(PR_ZOOM_MAX, round(self.pr_px_per_beat * 1.25))
            self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)

        @nb.on_change("phrase_sel")
        def _on_phrase_sel(ctx: Any) -> None:
            pid = str(ctx.value("phrase_sel"))
            if pid in self.controller.graph:
                self.run_command(format_command("view.focus", pid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("phrase_rename")
        def _on_phrase_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            phrase = self._active_phrase()
            if phrase is not None:
                self.run_command(format_command("node.rename", phrase.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_new_phrase")
        def _on_new_phrase(ctx: Any) -> None:
            n = len(self._phrases()) + 1
            res = self.run_command(format_command("phrase.create", name=f"Phrase {n}", bars=4), ctx=ctx)
            if res.ok and res.data.get("node"):
                nid = str(res.data["node"]["id"])
                self.run_command(format_command("view.focus", nid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_detect_key")
        def _on_detect_key(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is not None:
                self.run_command(format_command("key.detect", phrase.id, bind=True), ctx=ctx)

        @nb.on_click("btn_thaw_phrase")
        def _on_thaw_phrase(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is not None and not phrase.is_editable:
                self.run_command(format_command("node.thaw", phrase.id), ctx=ctx)

        @nb.on_change("voice_sel")
        def _on_voice_sel(ctx: Any) -> None:
            vid = str(ctx.value("voice_sel"))
            if vid in self.controller.graph:
                self.run_command(format_command("view.select_voice", vid), ctx=ctx, toast=False)

        @nb.on_change("snap_sel")
        def _on_snap_sel(ctx: Any) -> None:
            raw = str(ctx.value("snap_sel") or "").strip()
            phrase = self._active_phrase()
            if raw == "1/8T":
                self.snap_beats = round(1.0 / 3.0, 4)
                if phrase is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=3, default_ratios="none"), ctx=ctx, toast=False)
                return
            if raw == "1/16T":
                self.snap_beats = round(1.0 / 6.0, 4)
                if phrase is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=6, default_ratios="none"), ctx=ctx, toast=False)
                return
            if raw == "swing66":
                self.snap_beats = 0.5
                if phrase is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=2, default_ratios="2,1"), ctx=ctx, toast=False)
                return
            try:
                sb = float(raw)
                self.run_command(format_command("view.snap", sb), ctx=ctx, toast=False)
                if phrase is not None and self._active_rhythm_grid(phrase) is not None:
                    ds = max(1, min(8, int(round(1.0 / max(0.125, sb)))))
                    self.run_command(format_command("phrase.set_grid", phrase.id, default_subdiv=ds, default_ratios="none"), ctx=ctx, toast=False)
            except ValueError:
                pass

        def _apply_grid_split(
            ctx: Any,
            *,
            div: int | None = None,
            ratios: str | None = None,
            per_beat: bool = False,
            clear: bool = False,
        ) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            sel = self._pr_grid_sel
            if clear:
                if sel is not None:
                    self.run_command(format_command("phrase.set_grid", phrase.id, clear_span=f"{sel[0]:g}:{sel[1]:g}"), ctx=ctx, toast=False)
                    self._pr_grid_sel = None
                else:
                    self.run_command(format_command("phrase.set_grid", phrase.id, reset=True), ctx=ctx, toast=False)
                return
            assert div is not None
            if sel is not None:
                kw_g: dict[str, Any] = {"span": f"{sel[0]:g}:{sel[1]:g}", "div": div}
                if ratios is not None:
                    kw_g["ratios"] = ratios
                    if per_beat and (sel[1] - sel[0]) > 1.0 + 1e-4:
                        kw_g["per_beat"] = True
                self.run_command(format_command("phrase.set_grid", phrase.id, **kw_g), ctx=ctx, toast=False)
            else:
                kw_g = {"default_subdiv": div, "default_ratios": ratios or "none"}
                self.run_command(format_command("phrase.set_grid", phrase.id, **kw_g), ctx=ctx, toast=False)

        nb.on_click("btn_grid_div2")(lambda ctx: _apply_grid_split(ctx, div=2))
        nb.on_click("btn_grid_div3")(lambda ctx: _apply_grid_split(ctx, div=3))
        nb.on_click("btn_grid_div4")(lambda ctx: _apply_grid_split(ctx, div=4))
        nb.on_click("btn_grid_div5")(lambda ctx: _apply_grid_split(ctx, div=5))
        nb.on_click("btn_grid_sw")(lambda ctx: _apply_grid_split(ctx, div=2, ratios="2,1", per_beat=True))
        nb.on_click("btn_grid_sw_span")(lambda ctx: _apply_grid_split(ctx, div=2, ratios="2,1", per_beat=False))
        nb.on_click("btn_grid_clr")(lambda ctx: _apply_grid_split(ctx, clear=True))

        @nb.on_change("seed_input")
        def _on_seed_change(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            try:
                val = int(str(ev.get("value", "42")).strip())
                self.run_command(format_command("view.seed", val), ctx=ctx, toast=False)
            except ValueError:
                ctx.toast("Seed must be an integer")

        @nb.on_click("btn_roll_seed")
        def _on_roll_seed(ctx: Any) -> None:
            self.run_command(format_command("view.seed", random.randint(1, 99999)), ctx=ctx)

        @nb.on_click("btn_preview_guide")
        def _on_preview_guide(_ctx: Any) -> None:
            if self._active_wasm_voice() is not None:
                self.enqueue_render(engine_id="wasm_synth", async_mode=False)
            else:
                self.enqueue_render(engine_id="guide_synth", async_mode=False)

        @nb.on_click("btn_render_voice")
        def _on_render_voice(_ctx: Any) -> None:
            self.enqueue_render(engine_id=None, async_mode=True)

        @nb.on_change("lyrics_area")
        def _on_lyrics_change(ctx: Any, ev: dict[str, Any]) -> None:
            phrase = self._active_phrase()
            if phrase is not None:
                new_val = str(ev.get("value", ""))
                if new_val == self._phrase_lyrics(phrase):
                    return
                self.run_command(format_command("lyrics.set", phrase.id, new_val), ctx=ctx, toast=False)

        @nb.on_change("lyrics_source_sel")
        def _on_lyrics_source_sel(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            sel = str(ctx.value("lyrics_source_sel") or "").strip()
            cur_lnid = str(phrase.payload.get("lyrics_node_id") or "").strip()
            if sel == cur_lnid:
                return
            if not sel:
                self.run_command(format_command("lyrics.attach", phrase.id, "none"), ctx=ctx)
            elif sel in self.controller.graph:
                self.run_command(format_command("lyrics.attach", phrase.id, sel), ctx=ctx)

        @nb.on_click("btn_lyrics_source_act")
        def _on_lyrics_source_act(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            cur_lnid = str(phrase.payload.get("lyrics_node_id") or "").strip()
            if cur_lnid and cur_lnid in self.controller.graph:
                self.run_command(format_command("lyrics.attach", phrase.id, "none"), ctx=ctx)
            else:
                self.run_command(format_command("lyrics.attach", phrase.id, "new"), ctx=ctx)

        # --- Voice Editor Handlers (`SPEC-016`) ---

        @nb.on_change("voice_ed_sel")
        def _on_voice_ed_sel(ctx: Any) -> None:
            vid = str(ctx.value("voice_ed_sel"))
            if vid in self.controller.graph:
                self.run_command(format_command("view.focus", vid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("voice_ed_rename")
        def _on_voice_ed_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            v = self._active_voice()
            if v is not None:
                self.run_command(format_command("node.rename", v.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_new_voice")
        def _on_new_voice(ctx: Any) -> None:
            n = len(self._voices()) + 1
            res = self.run_command(format_command("voice.create", name=f"Voice {n}", role="vocal", engine="finnish_svs"), ctx=ctx)
            if res.ok and res.data.get("node"):
                self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("voice_role_tabs")
        def _on_voice_role(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                eng = str(v.payload.get("engine_id", ""))
                mref = str(v.payload.get("model_ref", ""))
                if forced_role_for_engine(eng, mref) is None:
                    self.run_command(format_command("voice.update", v.id, role=str(ctx.value("voice_role_tabs"))), ctx=ctx)

        @nb.on_change("voice_engine_sel")
        def _on_voice_engine(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                eng = str(ctx.value("voice_engine_sel"))
                if eng == "finnish_svs":
                    self.run_command(format_command("voice.update", v.id, engine=eng, model="finnish_svs_v2"), ctx=ctx)
                elif eng == "stem_synth":
                    dp = dict(v.payload.get("default_params") or {})
                    inst = resolve_stem_instrument(str(dp.get("instrument") or v.name or "piano"))
                    self.run_command(
                        format_command("voice.update", v.id, engine=eng, model=DEFAULT_STEM_MODEL_REF, instrument=inst),
                        ctx=ctx,
                    )
                elif eng == "wasm_synth":
                    carts = self._get_wasm_cartridges()
                    cur_m = str(v.payload.get("model_ref", "")).strip()
                    cart_id = cur_m if any(c.id == cur_m for c in carts) else (carts[0].id if carts else "")
                    self.run_command(format_command("voice.update", v.id, engine=eng, model=cart_id), ctx=ctx)
                elif eng == "guide_synth":
                    self.run_command(format_command("voice.update", v.id, engine=eng, model="guide_synth"), ctx=ctx)
                else:
                    cur_role = str(v.payload.get("role", "instrument"))
                    default_m = "stage5_fi_vocal_xl" if cur_role == "vocal" else "stage2_xl_super"
                    self.run_command(format_command("voice.update", v.id, engine=eng, model=default_m), ctx=ctx)

        @nb.on_change("voice_model_sel")
        def _on_voice_model(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, model=str(ctx.value("voice_model_sel"))), ctx=ctx)

        @nb.on_change("voice_stem_inst_sel")
        def _on_voice_stem_inst(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                inst = str(ctx.value("voice_stem_inst_sel"))
                self.run_command(
                    format_command("voice.update", v.id, model=DEFAULT_STEM_MODEL_REF, instrument=inst),
                    ctx=ctx,
                )

        @nb.on_change("voice_wasm_cart_sel")
        def _on_voice_wasm_cart(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                cid = str(ctx.value("voice_wasm_cart_sel"))
                self.run_command(format_command("voice.update", v.id, engine="wasm_synth", model=cid), ctx=ctx)

        @nb.on_change("voice_wasm_style_sel")
        def _on_voice_wasm_style(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                st = str(ctx.value("voice_wasm_style_sel"))
                self.run_command(format_command("voice.update", v.id, gesture_style=st), ctx=ctx)

        @nb.on_change("voice_wasm_intensity")
        def _on_voice_wasm_intensity(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                val = round(float(ctx.value("voice_wasm_intensity")), 2)
                self._stage_wasm_slider_change(v.id, "intensity", val, ctx=ctx)

        @nb.on_change("voice_wasm_expr")
        def _on_voice_wasm_expr(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                val = round(float(ctx.value("voice_wasm_expr")), 2)
                self._stage_wasm_slider_change(v.id, "expression", val, ctx=ctx)

        @nb.on_click("btn_wasm_reset_knobs")
        def _on_wasm_reset_knobs(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self._wasm_pending_kwargs.pop(v.id, None)
                self.run_command(format_command("voice.update", v.id, reset_knobs=True), ctx=ctx)

        @nb.on_click("btn_wasm_audition")
        def _on_wasm_audition(ctx: Any) -> None:
            ok = self._audition_wasm_cartridge()
            if not ok:
                ctx.toast("No WASM cartridge active")

        @nb.on_click("btn_wasm_live_toggle")
        def _on_wasm_live_toggle(ctx: Any) -> None:
            self.wasm_live_auto_recompute = not self.wasm_live_auto_recompute
            ctx.toast(f"WASM Live Auto-Recompute: {'ON' if self.wasm_live_auto_recompute else 'OFF'}")
            if self.wasm_live_auto_recompute:
                v = self._active_voice()
                if v is not None and str(v.payload.get("engine_id", "")) == "wasm_synth":
                    self._schedule_wasm_live_recompute(v.id)

        for _ki in range(8):
            def _make_wasm_knob_handler(idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    v = self._active_voice()
                    if v is None or not v.is_editable:
                        return
                    cart = self._active_wasm_cartridge(v)
                    if cart is None or idx >= len(cart.knobs):
                        return
                    kdef = cart.knobs[idx]
                    val = round(float(ctx.value(f"voice_wasm_knob_{idx}")), 3)
                    self._stage_wasm_slider_change(v.id, f"knob.{kdef.id}", val, ctx=ctx)
                return _h
            nb.on_change(f"voice_wasm_knob_{_ki}")(_make_wasm_knob_handler(_ki))

        @nb.on_change("voice_caption_area")
        def _on_voice_caption(ctx: Any, ev: dict[str, Any]) -> None:
            v = self._active_voice()
            if v is not None:
                self.run_command(format_command("voice.set_caption", v.id, str(ev.get("value", ""))), ctx=ctx, toast=False)

        @nb.on_change("voice_ref_input")
        def _on_voice_ref_input(ctx: Any, ev: dict[str, Any]) -> None:
            self._voice_ref_buf = str(ev.get("value", ""))
            if ev.get("submitted"):
                v = self._active_voice()
                if v is not None and v.is_editable:
                    self.run_command(format_command("voice.update", v.id, ref=self._voice_ref_buf.strip()), ctx=ctx)

        @nb.on_click("btn_voice_ref_apply")
        def _on_voice_ref_apply(ctx: Any) -> None:
            v = self._active_voice()
            if v is not None and v.is_editable:
                self.run_command(format_command("voice.update", v.id, ref=self._voice_ref_buf.strip()), ctx=ctx)

        @nb.on_click("btn_voice_edit_phrase")
        def _on_voice_edit_phrase(ctx: Any) -> None:
            self.run_command("focus.kind phrase open_editor=true", ctx=ctx, toast=False)

        @nb.on_click("btn_voice_refresh_takes")
        def _on_voice_refresh_takes(ctx: Any) -> None:
            v = self._active_voice()
            if v is None:
                return
            g = self.controller.graph
            targets: list[str] = []
            for nid in g.downstream(v.id, recursive=False):
                if nid not in g or not g.is_stale(nid):
                    continue
                dn = g.get(nid)
                d_cmd = str(getattr(dn.origin, "command", ""))
                if dn.kind == "realization" and dn.is_derived and d_cmd.startswith("audio.render.") and d_cmd != "audio.render.guide_synth":
                    targets.append(nid)
            if targets:
                self._hook_enqueue_nodes(targets)
                self.toast = f"Queued {len(targets)} take(s) for `{_display_name(v)}` in place"
                self._render_studio(ctx)

        # --- Value / Take / Generic Editor Handlers (`SPEC-016`) ---

        @nb.on_change("val_editor_input")
        def _on_val_editor_input(ctx: Any, ev: dict[str, Any]) -> None:
            self._val_edit_buf = str(ev.get("value", ""))
            if ev.get("submitted"):
                f = self._focal_node()
                if f is not None and f.is_editable and f.kind in ("decimal", "text"):
                    self.run_command(format_command("node.set", f.id, self._val_edit_buf.strip()), ctx=ctx)

        @nb.on_click("btn_val_apply")
        def _on_val_apply(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.is_editable and f.kind in ("decimal", "text"):
                self.run_command(format_command("node.set", f.id, self._val_edit_buf.strip()), ctx=ctx)

        @nb.on_click("btn_val_half")
        def _on_val_half(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="scale", factor="0.5", replace_id=f.id), ctx=ctx)

        @nb.on_click("btn_val_double")
        def _on_val_double(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="scale", factor="2", replace_id=f.id), ctx=ctx)

        @nb.on_click("btn_val_plus10")
        def _on_val_plus10(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="offset", delta="10", replace_id=f.id), ctx=ctx)

        @nb.on_click("btn_val_minus10")
        def _on_val_minus10(ctx: Any) -> None:
            f = self._focal_node()
            if f is not None and f.kind == "decimal":
                self.run_command(format_command("decimal.derive", f.id, op="offset", delta="-10", replace_id=f.id), ctx=ctx)

        # --- Track Arrangement Timeline Handlers (`SPEC-017`) ---

        @nb.on_change("track_sel")
        def _on_track_sel(ctx: Any) -> None:
            tid = str(ctx.value("track_sel"))
            if tid in self.controller.graph:
                self._tr_selected_clip_id = None
                self.run_command(format_command("view.focus", tid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_change("track_rename")
        def _on_track_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("node.rename", tr.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_new_track")
        def _on_new_track(ctx: Any) -> None:
            n = len(self._tracks()) + 1
            res = self.run_command(format_command("track.create", name=f"Arrangement {n}", bars=8), ctx=ctx)
            if res.ok and res.data.get("node"):
                self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_add_lane")
        def _on_tr_add_lane(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                n = len(tr.payload.get("lanes") or []) + 1
                self.run_command(format_command("track.add_lane", tr.id, label=f"Lane {n}", channel="piano"), ctx=ctx)

        @nb.on_change("tr_lane_label_in")
        def _on_tr_lane_label(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            val = str(ev.get("value", "")).strip()
            if tr is not None and tr.is_editable and lid and val:
                self.run_command(format_command("track.update_lane", tr.id, lane_id=lid, label=val), ctx=ctx)

        @nb.on_change("tr_lane_ch_in")
        def _on_tr_lane_ch(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            val = str(ev.get("value", "")).strip()
            if tr is not None and tr.is_editable and lid and val:
                self.run_command(format_command("track.update_lane", tr.id, lane_id=lid, channel=val), ctx=ctx)

        @nb.on_click("btn_tr_lane_up")
        def _on_tr_lane_up(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is not None and tr.is_editable and lid:
                self.run_command(format_command("track.move_lane", tr.id, lane_id=lid, dir="up"), ctx=ctx, toast=False)

        @nb.on_change("tr_marker_label_in")
        def _on_tr_marker_label(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            val = str(ev.get("value", "")).strip()
            if tr is None or not tr.is_editable or mb is None or not val:
                return
            cur_mk = next((m for m in (tr.payload.get("markers") or ()) if abs(float(m.get("beat", -999)) - mb) <= 0.05), None)
            col = str(cur_mk.get("color") or "").strip() if cur_mk else ""
            self.run_command(
                format_command("track.add_marker", tr.id, beat=round(mb, 4), label=val, color=col or None),
                ctx=ctx,
            )

        @nb.on_change("tr_marker_color_sel")
        def _on_tr_marker_color(ctx: Any) -> None:
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            col = str(ctx.value("tr_marker_color_sel") or "").strip()
            if tr is None or not tr.is_editable or mb is None or not col:
                return
            cur_mk = next((m for m in (tr.payload.get("markers") or ()) if abs(float(m.get("beat", -999)) - mb) <= 0.05), None)
            if cur_mk is None:
                return
            self.run_command(
                format_command("track.add_marker", tr.id, beat=round(mb, 4), label=str(cur_mk.get("label", "Section")), color=col),
                ctx=ctx,
                toast=False,
            )

        @nb.on_click("btn_tr_marker_del")
        def _on_tr_marker_del(ctx: Any) -> None:
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            if tr is not None and tr.is_editable and mb is not None:
                self.run_command(format_command("track.remove_marker", tr.id, beat=round(mb, 4)), ctx=ctx)
                self._tr_selected_marker_beat = None

        @nb.on_click("btn_tr_marker_done")
        def _on_tr_marker_done(ctx: Any) -> None:
            self._tr_selected_marker_beat = None
            self._render_studio(ctx)

        @nb.on_click("btn_tr_marker_loop")
        def _on_tr_marker_loop(ctx: Any) -> None:
            tr = self._active_track()
            mb = self._tr_selected_marker_beat
            if tr is None or mb is None:
                return
            markers = sorted(list(tr.payload.get("markers") or ()), key=lambda m: float(m.get("beat", 0.0)))
            next_b = self._tr_total_beats(tr)
            for mk in markers:
                kb = float(mk.get("beat", 0.0))
                if kb > mb + 0.05:
                    next_b = kb
                    break
            if next_b > mb + 0.25:
                self.run_command(format_command("view.loop", round(mb, 4), round(next_b, 4)), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_loop_toggle")
        def _on_tr_loop_toggle(ctx: Any) -> None:
            self.run_command("view.loop toggle", ctx=ctx, toast=False)

        @nb.on_click("btn_tr_loop_clear")
        def _on_tr_loop_clear(ctx: Any) -> None:
            self.run_command("view.loop off", ctx=ctx, toast=False)

        @nb.on_click("btn_tr_lane_down")
        def _on_tr_lane_down(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is not None and tr.is_editable and lid:
                self.run_command(format_command("track.move_lane", tr.id, lane_id=lid, dir="down"), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_lane_del")
        def _on_tr_lane_del(ctx: Any) -> None:
            tr = self._active_track()
            lid = self._tr_selected_lane_id
            if tr is not None and tr.is_editable and lid:
                res = self.run_command(format_command("track.delete_lane", tr.id, lane_id=lid, reassign=True), ctx=ctx)
                if res.ok and res.data.get("fallback_lane_id"):
                    self._tr_selected_lane_id = str(res.data["fallback_lane_id"])

        @nb.on_change("tr_auto_preset_sel")
        def _on_tr_auto_preset_sel(ctx: Any) -> None:
            val = str(ctx.value("tr_auto_preset_sel")).strip().lower()
            if val in AUTOMATION_PRESETS:
                self._tr_auto_preset = val

        @nb.on_click("btn_tr_add_auto")
        def _on_tr_add_auto(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            lanes = list(tr.payload.get("lanes") or [])
            lane_obj = next((ln for ln in lanes if ln.get("lane_id") == self._tr_selected_lane_id), None)
            if lane_obj is None and lanes:
                lane_obj = lanes[-1]
            ch = str(lane_obj.get("default_channel", "master")) if lane_obj else "master"
            lid = str(lane_obj.get("lane_id", "lane_auto")) if lane_obj else "lane_auto"
            pkey = self._tr_auto_preset if self._tr_auto_preset in AUTOMATION_PRESETS else "fade_in"
            param = str(AUTOMATION_PRESETS[pkey]["param"])
            # Find first non-overlapping 4-beat slot for `(ch, param)`
            next_b = 0.0
            for au in tr.payload.get("automations") or ():
                if au.get("channel") == ch and au.get("param") == param:
                    next_b = max(next_b, float(au.get("start_beat", 0.0)) + float(au.get("duration_beats", 4.0)))
            res = self.run_command(
                format_command("track.add_auto_preset", tr.id, preset=pkey, lane=lid, beat=next_b, dur=4, channel=ch),
                ctx=ctx,
            )
            if res.ok and res.data.get("auto_id"):
                self._tr_selected_auto_id = str(res.data["auto_id"])
                self._tr_selected_clip_id = None

        @nb.on_click("btn_tr_edit_curve")
        def _on_tr_edit_curve(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not self._tr_selected_auto_id:
                return
            au = next((a for a in (tr.payload.get("automations") or ()) if a.get("auto_id") == self._tr_selected_auto_id), None)
            if au and au.get("curve_node_id") and str(au["curve_node_id"]) in self.controller.graph:
                self._curve_selected_pt = 0
                self.run_command(format_command("view.focus", str(au["curve_node_id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_copy")
        def _on_tr_copy(ctx: Any) -> None:
            self._track_copy_selected(ctx)

        @nb.on_click("btn_tr_paste")
        def _on_tr_paste(ctx: Any) -> None:
            self._track_paste_clipboard(ctx)

        @nb.on_click("btn_tr_dup")
        def _on_tr_dup(ctx: Any) -> None:
            self._track_duplicate_selected(ctx)

        # --- Interactive GPU `curve` Kind Editor Handlers (`SPEC-028`) ---

        @nb.on_change("curve_rename")
        def _on_curve_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            focal = self._focal_node()
            val = str(ev.get("value", "")).strip()
            if focal is not None and focal.kind == "curve" and val:
                self.run_command(format_command("node.rename", focal.id, val), ctx=ctx)

        def _make_cv_preset(pk: str) -> Any:
            def _h(ctx: Any) -> None:
                focal = self._focal_node()
                if focal is not None and focal.kind == "curve" and focal.is_editable:
                    self._curve_selected_pt = 0
                    self.run_command(format_command("curve.apply_preset", focal.id, preset=pk), ctx=ctx)
            return _h

        for _cpk in AUTOMATION_PRESETS:
            nb.on_click(f"btn_cv_pre_{_cpk}")(_make_cv_preset(_cpk))

        @nb.on_click("btn_cv_tog_interp")
        def _on_cv_tog_interp(ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve" and focal.is_editable and self._curve_selected_pt is not None:
                self.run_command(format_command("curve.toggle_interp", focal.id, idx=self._curve_selected_pt), ctx=ctx)

        @nb.on_click("btn_cv_del_pt")
        def _on_cv_del_pt(ctx: Any) -> None:
            focal = self._focal_node()
            if focal is not None and focal.kind == "curve" and focal.is_editable and self._curve_selected_pt is not None:
                idx = self._curve_selected_pt
                res = self.run_command(format_command("curve.delete_point", focal.id, idx=idx), ctx=ctx)
                if res.ok:
                    pts = focal.payload.get("points") or []
                    self._curve_selected_pt = max(0, min(idx - 1, len(pts) - 2)) if len(pts) > 1 else None

        @nb.on_click("btn_cv_back_track")
        def _on_cv_back_track(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None:
                self.run_command(format_command("view.focus", tr.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_render")
        def _on_tr_render(ctx: Any) -> None:
            tr = self._active_track()
            bd = self._active_mix_board()
            if tr is not None:
                self.run_command(
                    format_command("track.render", tr.id, mixer=bd.id if bd else None, **{"async": True}),
                    ctx=ctx,
                )

        @nb.on_click("btn_tr_zoom_out")
        def _on_tr_zoom_out(_ctx: Any) -> None:
            self.tr_px_per_beat = max(TR_ZOOM_MIN, round(self.tr_px_per_beat * 0.8))
            self._set_tr_left_beat(self.tr_left_beat)

        @nb.on_click("btn_tr_zoom_in")
        def _on_tr_zoom_in(_ctx: Any) -> None:
            self.tr_px_per_beat = min(TR_ZOOM_MAX, round(self.tr_px_per_beat * 1.25))
            self._set_tr_left_beat(self.tr_left_beat)

        @nb.on_click("btn_tr_bars_dec")
        def _on_tr_bars_dec(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                cur = int(round(float(tr.payload.get("length_bars", 8))))
                self.run_command(format_command("track.set_bars", tr.id, max(1, cur - 4)), ctx=ctx, toast=False)

        @nb.on_click("btn_tr_bars_inc")
        def _on_tr_bars_inc(ctx: Any) -> None:
            tr = self._active_track()
            if tr is not None and tr.is_editable:
                cur = int(round(float(tr.payload.get("length_bars", 8))))
                self.run_command(format_command("track.set_bars", tr.id, min(128, cur + 4)), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_bars_dec")
        def _on_pr_bars_dec(ctx: Any) -> None:
            p = self._active_phrase()
            if p is not None and p.is_editable:
                cur = int(round(float(p.payload.get("length_bars", 4))))
                self.run_command(format_command("phrase.set_bars", p.id, max(1, cur - 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_bars_inc")
        def _on_pr_bars_inc(ctx: Any) -> None:
            p = self._active_phrase()
            if p is not None and p.is_editable:
                cur = int(round(float(p.payload.get("length_bars", 4))))
                self.run_command(format_command("phrase.set_bars", p.id, min(64, cur + 1)), ctx=ctx, toast=False)

        @nb.on_change("phrase_meter_sel")
        def _on_phrase_meter_sel(ctx: Any) -> None:
            p = self._active_phrase()
            ts = str(ctx.value("phrase_meter_sel")).strip()
            if p is not None and p.is_editable and ts and ts != self._phrase_time_sig(p):
                self.run_command(format_command("phrase.set_meter", p.id, ts), ctx=ctx)

        @nb.on_change("pr_mask_sel")
        def _on_pr_mask_sel(ctx: Any) -> None:
            p = self._active_phrase()
            raw = str(ctx.value("pr_mask_sel")).strip()
            if p is not None:
                self.run_command(format_command("phrase.set_mask", p.id, raw or "off"), ctx=ctx, toast=False)
            else:
                self.run_command(format_command("view.mask", raw or "off"), ctx=ctx, toast=False)

        @nb.on_click("btn_pr_mask_enforce")
        def _on_pr_mask_enforce(ctx: Any) -> None:
            p = self._active_phrase()
            if p is not None:
                cur_enf = self._active_mask_enforced(p)
                self.run_command(format_command("phrase.set_mask", p.id, enforce=not cur_enf), ctx=ctx, toast=False)
            else:
                self.run_command(format_command("view.mask", enforce=not self.pr_mask_enforce), ctx=ctx, toast=False)

        @nb.on_change("track_meter_sel")
        def _on_track_meter_sel(ctx: Any) -> None:
            tr = self._active_track()
            ts = str(ctx.value("track_meter_sel")).strip()
            if tr is not None and tr.is_editable and ts and ts != str(tr.payload.get("time_sig") or "4/4"):
                self.run_command(format_command("track.set_meter", tr.id, ts), ctx=ctx)

        @nb.on_change("tr_meter_bar_in")
        def _on_tr_meter_bar_in(_ctx: Any, ev: dict[str, Any]) -> None:
            self._tr_meter_bar_str = str(ev.get("value", "5")).strip()

        @nb.on_change("tr_meter_change_sel")
        def _on_tr_meter_change_sel(ctx: Any) -> None:
            self._tr_meter_change_ts = str(ctx.value("tr_meter_change_sel")).strip() or "3/4"

        @nb.on_click("btn_tr_add_meter")
        def _on_tr_add_meter(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            try:
                bar_no = int(self._tr_meter_bar_str)
            except ValueError:
                ctx.toast("Bar must be an integer >= 1")
                return
            self.run_command(format_command("track.set_meter", tr.id, self._tr_meter_change_ts, bar=bar_no), ctx=ctx)

        @nb.on_click("btn_tr_rm_meter")
        def _on_tr_rm_meter(ctx: Any) -> None:
            tr = self._active_track()
            if tr is None or not tr.is_editable:
                return
            try:
                bar_no = int(self._tr_meter_bar_str)
            except ValueError:
                ctx.toast("Bar must be an integer >= 2")
                return
            self.run_command(format_command("track.remove_meter", tr.id, bar=bar_no), ctx=ctx)

        @nb.on_click("btn_pr_oct_down")
        def _on_pr_oct_down(ctx: Any) -> None:
            self._transpose_active_phrase_notes(ctx, -12)

        @nb.on_click("btn_pr_oct_up")
        def _on_pr_oct_up(ctx: Any) -> None:
            self._transpose_active_phrase_notes(ctx, +12)

        # --- Composable Note Shell ("Nuottikuori") Handlers (`SPEC-026`) ---

        def _make_shell_toggle(sh_type: str) -> Any:
            def _h(ctx: Any) -> None:
                phrase = self._active_phrase()
                if phrase is None or not phrase.is_editable or not self.selected_note_indices:
                    return
                idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(phrase.payload.get("notes") or []))
                if not idxs:
                    return
                self._active_shell_type = sh_type
                idx_s = ",".join(str(i) for i in idxs)
                self.run_command(format_command("note.toggle_shell", phrase.id, idx=idx_s, type=sh_type), ctx=ctx)
            return _h

        for _st in VALID_NOTE_SHELL_TYPES:
            nb.on_click(f"btn_shell_{_st}")(_make_shell_toggle(_st))

        @nb.on_click("btn_shell_clear")
        def _on_shell_clear(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable or not self.selected_note_indices:
                return
            idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(phrase.payload.get("notes") or []))
            if not idxs:
                return
            self.run_command(
                format_command("note.clear_shells", phrase.id, idx=",".join(str(i) for i in idxs)),
                ctx=ctx,
            )

        def _shell_param_step(ctx: Any, slot_idx: int, direction: int) -> None:
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable or not self.selected_note_indices:
                return
            notes = list(phrase.payload.get("notes") or [])
            idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
            if not idxs:
                return
            nt0 = notes[idxs[0]]
            worn = list(nt0.get("shells") or [])
            if not worn:
                return
            st = self._active_shell_type
            sh = find_note_shell(worn, st)
            if sh is None:
                sh = dict(worn[0])
                st = str(sh["type"])
                self._active_shell_type = st
            param_defs: dict[str, list[tuple[str, float, float, float]]] = {
                "slide": [("in_st", 1.0, -12.0, 12.0), ("out_st", 1.0, -12.0, 12.0)],
                "vibrato": [("depth_cents", 8.0, 5.0, 150.0), ("rate_hz", 0.5, 2.0, 12.0)],
                "grace": [("in_st", 1.0, -7.0, 7.0), ("in_beats", 0.04, 0.04, 0.25)],
                "fall": [("out_st", 1.0, -12.0, -1.0), ("out_beats", 0.1, 0.1, 1.0)],
                "tremolo": [("depth", 0.1, 0.05, 0.95), ("rate_hz", 1.0, 3.0, 20.0)],
                "volume": [("gain_db", 1.5, -18.0, 12.0)],
                "swell": [("peak_pos", 0.1, 0.15, 0.9), ("min_gain", 0.1, 0.05, 0.9)],
                "accent": [("boost", 0.1, 1.05, 1.8), ("decay_frac", 0.1, 0.1, 0.8)],
                "staccato": [("gate", 0.1, 0.15, 0.85)],
                "sustain": [("extra_beats", 0.5, 0.25, 4.0)],
            }
            pdefs = param_defs.get(st) or []
            if slot_idx >= len(pdefs):
                return
            pkey, step, lo, hi = pdefs[slot_idx]
            cur_v = float(sh.get(pkey, NOTE_SHELL_SPECS[st]["defaults"][pkey]))
            nxt_v = round(max(lo, min(hi, cur_v + direction * step)), 3)
            idx_s = ",".join(str(i) for i in idxs)
            if st == "slide":
                self.run_command(format_command("note.set_slide", phrase.id, idx=idx_s, **{pkey: nxt_v}), ctx=ctx, toast=False)
            else:
                self.run_command(format_command("note.set_shell", phrase.id, idx=idx_s, type=st, **{pkey: nxt_v}), ctx=ctx, toast=False)

        def _make_shell_param_handler(slot_idx: int, direction: int) -> Any:
            def _h(ctx: Any) -> None:
                _shell_param_step(ctx, slot_idx, direction)
            return _h

        for _pi in range(2):
            nb.on_click(f"btn_sh_p{_pi}_dec")(_make_shell_param_handler(_pi, -1))
            nb.on_click(f"btn_sh_p{_pi}_inc")(_make_shell_param_handler(_pi, +1))

        # --- Mixer Console & Bottom FX Rack Handlers (`SPEC-017` + `SPEC-018`) ---

        @nb.on_change("mix_board_sel")
        def _on_mix_board_sel(ctx: Any) -> None:
            bid = str(ctx.value("mix_board_sel"))
            if bid in self.controller.graph:
                self.run_command(format_command("view.focus", bid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_mix_add_ch")
        def _on_mix_add_ch(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None and bd.is_editable:
                n = len(bd.payload.get("channel_ids") or []) + 1
                res = self.run_command(format_command("mixer.create_channel", bd.id, name=f"Channel {n}"), ctx=ctx)
                if res.ok and res.data.get("node"):
                    self.selected_mixer_channel_id = str(res.data["node"]["id"])

        @nb.on_click("btn_mix_bounce")
        def _on_mix_bounce(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                self.run_command(format_command("mixer.bounce", bd.id), ctx=ctx)

        @nb.on_click("btn_export_master")
        def _on_export_master(ctx: Any) -> None:
            tr = self._active_track()
            bd = self._active_mix_board()
            res = self.run_command(
                format_command("export.master", track=tr.id if tr else None, mixer=bd.id if bd else None),
                ctx=ctx,
            )
            if res.ok:
                self._last_export_summary = res.summary

        for _mi in range(8):
            def _make_mute_h(slot_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= slot_idx < len(self._mixer_channel_slots):
                        self.run_command(format_command("mixer.toggle_mute", self._mixer_channel_slots[slot_idx]), ctx=ctx, toast=False)
                return _h

            def _make_solo_h(slot_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= slot_idx < len(self._mixer_channel_slots):
                        self.run_command(format_command("mixer.toggle_solo", self._mixer_channel_slots[slot_idx]), ctx=ctx, toast=False)
                return _h

            nb.on_click(f"btn_mix_mute_{_mi}")(_make_mute_h(_mi))
            nb.on_click(f"btn_mix_solo_{_mi}")(_make_solo_h(_mi))

        @nb.on_change("fx_preset_sel")
        def _on_fx_preset_sel(ctx: Any) -> None:
            fid = self._fx_active_chain_id
            preset = str(ctx.value("fx_preset_sel")).strip()
            if fid and fid in self.controller.graph and preset in FX_ROLE_PRESETS:
                self.run_command(format_command("fx.apply_preset", fid, preset), ctx=ctx)

        @nb.on_change("fx_add_sel")
        def _on_fx_add_sel(ctx: Any) -> None:
            self._fx_add_type = str(ctx.value("fx_add_sel")).strip().lower()

        @nb.on_click("btn_fx_add")
        def _on_fx_add(ctx: Any) -> None:
            fid = self._fx_active_chain_id
            if fid and fid in self.controller.graph:
                self.run_command(format_command("fx.add_module", fid, type=self._fx_add_type or "room"), ctx=ctx)

        # --- Selected Channel Inspector Handlers (`SPEC-019`) ---

        def _selected_mix_owner() -> Node | None:
            bd = self._active_mix_board()
            if self.selected_mixer_channel_id == "__master__":
                return bd
            if self.selected_mixer_channel_id and self.selected_mixer_channel_id in self.controller.graph:
                return self.controller.graph.get(self.selected_mixer_channel_id)
            return bd

        @nb.on_click("btn_mix_strip_prev")
        def _on_mix_strip_prev(_ctx: Any) -> None:
            self._mixer_strip_scroll = max(0, self._mixer_strip_scroll - 1)

        @nb.on_click("btn_mix_strip_next")
        def _on_mix_strip_next(_ctx: Any) -> None:
            self._mixer_strip_scroll += 1

        @nb.on_change("mix_ch_name")
        def _on_mix_ch_name(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None:
                self.run_command(format_command("node.rename", owner.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_change("mix_ch_key")
        def _on_mix_ch_key(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                self.run_command(format_command("mixer.set_channel_key", owner.id, str(ev.get("value", "")).strip()), ctx=ctx)

        @nb.on_click("btn_mix_del_ch")
        def _on_mix_del_ch(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                self.selected_mixer_channel_id = None
                self.run_command(format_command("mixer.delete_channel", owner.id), ctx=ctx)

        @nb.on_click("btn_mix_ch_left")
        def _on_mix_ch_left(ctx: Any) -> None:
            bd = self._active_mix_board()
            owner = _selected_mix_owner()
            if bd is not None and owner is not None and owner.kind == "mix_channel":
                res = self.run_command(format_command("mixer.move_channel", bd.id, owner.id, dir="left"), ctx=ctx, toast=False)
                if res.ok and "index" in res.data:
                    idx = int(res.data["index"])
                    if idx < self._mixer_strip_scroll:
                        self._mixer_strip_scroll = idx

        @nb.on_click("btn_mix_ch_right")
        def _on_mix_ch_right(ctx: Any) -> None:
            bd = self._active_mix_board()
            owner = _selected_mix_owner()
            if bd is not None and owner is not None and owner.kind == "mix_channel":
                res = self.run_command(format_command("mixer.move_channel", bd.id, owner.id, dir="right"), ctx=ctx, toast=False)
                if res.ok and "index" in res.data:
                    idx = int(res.data["index"])
                    if idx >= self._mixer_strip_scroll + max(1, len(self._mixer_channel_slots)):
                        self._mixer_strip_scroll = max(0, idx - max(1, len(self._mixer_channel_slots)) + 1)

        @nb.on_change("mix_ch_gain_in")
        def _on_mix_ch_gain_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None:
                try:
                    val = float(str(ev.get("value", "0")).strip())
                    self.run_command(format_command("mixer.set_gain", owner.id, val), ctx=ctx, toast=False)
                except ValueError:
                    ctx.toast("Gain must be a number in dB")

        @nb.on_click("btn_mix_gain_zero")
        def _on_mix_gain_zero(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None:
                self.run_command(format_command("mixer.set_gain", owner.id, 0.0), ctx=ctx, toast=False)

        @nb.on_change("mix_ch_pan_in")
        def _on_mix_ch_pan_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                try:
                    val = float(str(ev.get("value", "0")).strip())
                    self.run_command(format_command("mixer.set_pan", owner.id, val), ctx=ctx, toast=False)
                except ValueError:
                    ctx.toast("Pan must be in [-1, 1]")

        @nb.on_click("btn_mix_pan_center")
        def _on_mix_pan_center(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel":
                self.run_command(format_command("mixer.set_pan", owner.id, 0.0), ctx=ctx, toast=False)

        @nb.on_change("mix_master_lufs_in")
        def _on_mix_master_lufs_in(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            bd = self._active_mix_board()
            if bd is not None:
                try:
                    val = float(str(ev.get("value", "-14")).strip())
                    self.run_command(format_command("mixer.set_lufs", bd.id, val), ctx=ctx)
                except ValueError:
                    ctx.toast("LUFS must be in [-24, -6]")

        @nb.on_click("btn_mix_lufs_dec")
        def _on_mix_lufs_dec(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                cur = self._resolve_decimal_param(bd, "target_lufs_node_id", "target_lufs", -14.0)
                self.run_command(format_command("mixer.set_lufs", bd.id, max(-24.0, round(cur - 1.0, 1))), ctx=ctx, toast=False)

        @nb.on_click("btn_mix_lufs_inc")
        def _on_mix_lufs_inc(ctx: Any) -> None:
            bd = self._active_mix_board()
            if bd is not None:
                cur = self._resolve_decimal_param(bd, "target_lufs_node_id", "target_lufs", -14.0)
                self.run_command(format_command("mixer.set_lufs", bd.id, min(-6.0, round(cur + 1.0, 1))), ctx=ctx, toast=False)

        @nb.on_change("mix_send_target_sel")
        def _on_mix_send_target_sel(ctx: Any) -> None:
            self._mix_send_target_id = str(ctx.value("mix_send_target_sel")).strip()

        @nb.on_click("btn_mix_add_send")
        def _on_mix_add_send(ctx: Any) -> None:
            owner = _selected_mix_owner()
            if owner is not None and owner.kind == "mix_channel" and self._mix_send_target_id:
                self.run_command(format_command("mixer.add_send", owner.id, target=self._mix_send_target_id, level=0.2), ctx=ctx)

        for _si in range(3):
            def _make_send_pre(s_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= s_idx < len(self._mix_insp_sends):
                        ch_id, sid = self._mix_insp_sends[s_idx]
                        self.run_command(format_command("mixer.toggle_send_pre", ch_id, send_id=sid), ctx=ctx, toast=False)
                return _h

            def _make_send_rm(s_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    if 0 <= s_idx < len(self._mix_insp_sends):
                        ch_id, sid = self._mix_insp_sends[s_idx]
                        self.run_command(format_command("mixer.remove_send", ch_id, send_id=sid), ctx=ctx)
                return _h

            nb.on_click(f"btn_send_pre_{_si}")(_make_send_pre(_si))
            nb.on_click(f"btn_send_rm_{_si}")(_make_send_rm(_si))

        @nb.on_click("btn_fx_scroll_left")
        def _on_fx_scroll_left(ctx: Any) -> None:
            self._fx_rack_scroll = max(0, self._fx_rack_scroll - 1)
            self._render_studio(ctx)

        @nb.on_click("btn_fx_scroll_right")
        def _on_fx_scroll_right(ctx: Any) -> None:
            self._fx_rack_scroll += 1
            self._render_studio(ctx)

        for _fi in range(12):
            def _make_fx_tog(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if fid and fid in self.controller.graph:
                        self.run_command(format_command("fx.toggle_module", fid, idx=mod_idx), ctx=ctx, toast=False)
                return _h

            def _make_fx_rm(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if fid and fid in self.controller.graph:
                        self.run_command(format_command("fx.remove_module", fid, idx=mod_idx), ctx=ctx)
                return _h

            def _make_fx_mv(mod_idx: int, direction: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if fid and fid in self.controller.graph:
                        self.run_command(format_command("fx.move_module", fid, idx=mod_idx, dir=direction), ctx=ctx, toast=False)
                return _h

            def _make_fx_sc(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if not fid or fid not in self.controller.graph:
                        return
                    g = self.controller.graph
                    fn = g.get(fid)
                    mods = fn.payload.get("modules") or []
                    if not (0 <= mod_idx < len(mods)):
                        return
                    owner = _selected_mix_owner()
                    cur_sc = str(mods[mod_idx].get("sidechain_node_id") or "")
                    cands = ["none"] + [ch.id for ch in g.nodes(kind="mix_channel") if owner is None or ch.id != owner.id]
                    nxt = cands[(cands.index(cur_sc) + 1) % len(cands)] if cur_sc in cands else (cands[1] if len(cands) > 1 else "none")
                    self.run_command(format_command("fx.set_sidechain", fid, idx=mod_idx, source=nxt), ctx=ctx)
                return _h

            nb.on_click(f"btn_fx_tog_{_fi}")(_make_fx_tog(_fi))
            nb.on_click(f"btn_fx_rm_{_fi}")(_make_fx_rm(_fi))
            nb.on_click(f"btn_fx_left_{_fi}")(_make_fx_mv(_fi, -1))
            nb.on_click(f"btn_fx_right_{_fi}")(_make_fx_mv(_fi, +1))
            nb.on_click(f"btn_fx_sc_{_fi}")(_make_fx_sc(_fi))

            def _make_fx_wasm_swap(mod_idx: int) -> Any:
                def _h(ctx: Any) -> None:
                    fid = self._fx_active_chain_id
                    if not fid or fid not in self.controller.graph:
                        return
                    cid = str(ctx.value(f"fx_wasm_cart_{mod_idx}")).strip()
                    if cid:
                        self.run_command(
                            format_command("fx.set_param", fid, idx=mod_idx, key="cartridge_id", value=cid),
                            ctx=ctx,
                        )
                return _h

            nb.on_change(f"fx_wasm_cart_{_fi}")(_make_fx_wasm_swap(_fi))

            for _pi in range(4):
                def _make_fx_step(mod_idx: int, param_idx: int, direction: int) -> Any:
                    def _h(ctx: Any) -> None:
                        fid = self._fx_active_chain_id
                        if not fid or fid not in self.controller.graph:
                            return
                        fn = self.controller.graph.get(fid)
                        mods = fn.payload.get("modules") or []
                        if not (0 <= mod_idx < len(mods)):
                            return
                        m = mods[mod_idx]
                        mtype = str(m.get("type", "")).lower()
                        if mtype == "wasm_fx":
                            cid = str(m.get("cartridge_id") or "")
                            cart = next((c for c in self._get_wasm_fx_cartridges() if c.id == cid), None)
                            if cart is None or not (0 <= param_idx < len(cart.knobs)):
                                return
                            k = cart.knobs[param_idx]
                            knobs_d = m.get("knobs") if isinstance(m.get("knobs"), Mapping) else {}
                            staged_k = (fid, mod_idx, f"knob.{k.id}")
                            cur = float(self._fx_pending_edits.pop(staged_k, knobs_d.get(k.id, k.default)))
                            nxt = k.clamp_value(round(cur + direction * k.step, 4))
                            self.run_command(
                                format_command("fx.set_param", fid, idx=mod_idx, key=f"knob.{k.id}", value=nxt),
                                ctx=ctx,
                                toast=False,
                            )
                            return
                        specs = FX_MODULE_PARAMS.get(mtype) or []
                        if not (0 <= param_idx < len(specs)):
                            return
                        pkey, _sl, _unit, step, lo, hi = specs[param_idx]
                        cur = float(self._fx_pending_edits.pop((fid, mod_idx, pkey), m.get(pkey, 0.0)))
                        nxt = max(lo, min(hi, round(cur + direction * step, 3)))
                        self.run_command(format_command("fx.set_param", fid, idx=mod_idx, key=pkey, value=nxt), ctx=ctx, toast=False)
                    return _h

                nb.on_click(f"btn_fx_dec_{_fi}_{_pi}")(_make_fx_step(_fi, _pi, -1))
                nb.on_click(f"btn_fx_inc_{_fi}_{_pi}")(_make_fx_step(_fi, _pi, +1))

        @nb.on_event("file_drop")
        def _on_file_drop(ctx: Any, ev: dict[str, Any]) -> None:
            paths = ev.get("paths") or []
            if not paths:
                return
            first_path = str(paths[0])
            if first_path.lower().endswith(".sswasmfx.zip"):
                self._wasm_fx_cart_cache = None
                self.run_command(format_command("wasm_fx.import", first_path), ctx=ctx)
                return
            focal = self._focal_node()
            target_voice = focal if (focal is not None and focal.kind == "voice") else self._active_voice()
            if first_path.lower().endswith((".sswasm.zip", ".zip")):
                v_arg = target_voice.id if (target_voice is not None and target_voice.is_editable) else None
                self._wasm_cart_cache = None
                self.run_command(format_command("wasm.import", first_path, voice=v_arg), ctx=ctx)
                return
            if target_voice is not None and target_voice.is_editable:
                self._voice_ref_buf = first_path
                self._voice_ref_node_id = target_voice.id
                self.run_command(format_command("voice.update", target_voice.id, ref=first_path), ctx=ctx)

        # --- Canvas Actions & Inspector ---

        @nb.on_change("chk_show_hidden")
        def _on_toggle_hidden(ctx: Any) -> None:
            self.run_command(format_command("view.toggle_hidden", bool(ctx.value("chk_show_hidden"))), ctx=ctx, toast=False)

        @nb.on_click("btn_refresh_stale")
        def _on_refresh_stale(ctx: Any) -> None:
            self.run_command("graph.refresh_stale active_only=true async=true", ctx=ctx)

        @nb.on_click("btn_prune_unused")
        def _on_prune_unused(ctx: Any) -> None:
            self.run_command("graph.prune_unused", ctx=ctx)

        @nb.on_click("btn_insp_open_editor")
        def _on_insp_open_editor(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("view.focus", nid, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_insp_ctx_menu")
        def _on_insp_ctx_menu(_ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                vw, _vh = self._logical_viewport()
                self.open_context_menu(nid, vw - 630.0, 140.0)

        @nb.on_click("btn_insp_thaw")
        def _on_insp_thaw(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.thaw", nid, rebind_tags=True), ctx=ctx)

        @nb.on_click("btn_insp_detach")
        def _on_insp_detach(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.detach", nid), ctx=ctx)

        @nb.on_click("btn_insp_recompute")
        def _on_insp_recompute(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.recompute", nid, **{"async": True}), ctx=ctx)

        @nb.on_click("btn_insp_delete")
        def _on_insp_delete(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                self.run_command(format_command("node.delete", nid), ctx=ctx)

        # Context menu inline Name field & Replace-with-Named controls
        @nb.on_change("ctx_rename_input")
        def _on_ctx_rename_change(ctx: Any, ev: dict[str, Any]) -> None:
            self._ctx_rename_val = str(ev.get("value", ""))
            if ev.get("submitted") and self._context_menu:
                nid = str(self._context_menu["node_id"])
                self._context_menu = None
                self.run_command(format_command("node.rename", nid, self._ctx_rename_val.strip()), ctx=ctx)

        @nb.on_click("btn_ctx_rename_save")
        def _on_ctx_rename_save(ctx: Any) -> None:
            if self._context_menu:
                nid = str(self._context_menu["node_id"])
                self._context_menu = None
                self.run_command(format_command("node.rename", nid, self._ctx_rename_val.strip()), ctx=ctx)

        @nb.on_change("ctx_replace_sel")
        def _on_ctx_replace_sel(ctx: Any) -> None:
            self._ctx_replace_target = str(ctx.value("ctx_replace_sel"))

        @nb.on_click("btn_ctx_replace_apply")
        def _on_ctx_replace_apply(ctx: Any) -> None:
            if self._context_menu and self._ctx_replace_target:
                old_id = str(self._context_menu["node_id"])
                new_id = self._ctx_replace_target
                self._context_menu = None
                self.run_command(format_command("node.replace", old_id, new_id), ctx=ctx)

        # Register up to 16 universal NodeContextMenu action button handlers (`BUG-027`)
        for _i in range(16):
            def _make_ctx_handler(idx: int) -> Any:
                def _handler(ctx: Any) -> None:
                    menu = self._context_menu
                    if not menu:
                        return
                    items = menu.get("items") or []
                    self._context_menu = None
                    if 0 <= idx < len(items):
                        _lbl, cmd_line, _col = items[idx]
                        self.run_command(cmd_line, ctx=ctx)
                return _handler
            nb.on_click(f"ctx_item_{_i}")(_make_ctx_handler(_i))

        @nb.on_event("card_select")
        def _on_card_select(_ctx: Any, ev: dict[str, Any]) -> None:
            cid = ev.get("card_id")
            if cid and str(cid) in self.controller.graph:
                self._hook_node_selected(str(cid))

        # --- Universal HitRegion Pointer / Wheel / Key Handlers ---

        @nb.on_event("pointer_down")
        def _on_pointer_down(ctx: Any, ev: dict[str, Any]) -> None:
            rid = str(ev.get("region_id") or "")
            btn = str(ev.get("button", "left"))
            scr = ev.get("screen") or [200.0, 120.0]
            sx, sy = float(scr[0]), float(scr[1])
            if self.recorder.is_recording:
                self.recorder.record_cursor(sx, sy, clicked=True)
            clicks = int(ev.get("clicks", 1))

            # Clicking backdrop closes open context menu, compose modal, or help card cleanly
            if rid == "ctx_backdrop":
                self._context_menu = None
                return
            if rid == "compose_backdrop":
                self.show_compose = False
                return
            if rid == "vd_backdrop":
                self.show_voice_designer = False
                return
            if rid == "help_backdrop":
                self.show_help = False
                return
            if rid == "song_info_backdrop":
                self._flush_song_info_drafts(ctx=ctx, toast=False)
                self.show_song_info = False
                return

            # Universal right-click on ANY node surface (`node:<id>`, `crumb:<id>`, `card:<id>`)
            if rid.startswith("node:"):
                target_id = rid[len("node:") :]
                if btn == "right" and target_id in self.controller.graph:
                    self.open_context_menu(target_id, sx, sy)
                return

            # Collapsible DAG Outliner section headers (`outliner_sec:<TITLE>`) (`WRK-049`)
            if rid.startswith("outliner_sec:"):
                sec_t = rid[len("outliner_sec:") :]
                if btn == "left":
                    if sec_t in self._outliner_collapsed:
                        self._outliner_collapsed.discard(sec_t)
                    else:
                        self._outliner_collapsed.add(sec_t)
                    self._render_studio(ctx)
                return

            # Left DAG Outliner row clicks (`outliner:<node_id>`)
            # Green `+` button inside Left DAG Outliner Rail: place Take or nested Track into active editable Track!
            if rid.startswith("outliner_add:"):
                src_id = rid[len("outliner_add:") :]
                if btn != "left" or src_id not in self.controller.graph:
                    return
                tr = self._active_track()
                if tr is None or not tr.is_editable or tr.id == src_id:
                    return
                lanes = list(tr.payload.get("lanes") or [])
                lane_id = self._tr_selected_lane_id if any(ln.get("lane_id") == self._tr_selected_lane_id for ln in lanes) else (lanes[0]["lane_id"] if lanes else "lane_1")
                next_beat = 0.0
                for cl in tr.payload.get("clips") or ():
                    if cl.get("lane_id") == lane_id:
                        end_b = float(cl.get("start_beat", 0.0)) + self._clip_duration_beats(cl)
                        next_beat = max(next_beat, math.ceil(end_b))
                res = self.run_command(format_command("track.add_clip", tr.id, src_id, lane=lane_id, beat=next_beat), ctx=ctx)
                if res.ok and res.data.get("clip_id"):
                    self._tr_selected_clip_ids = {str(res.data["clip_id"])}
                    self._tr_selected_auto_ids.clear()
                return

            if rid.startswith("outliner:"):
                target_id = rid[len("outliner:") :]
                if target_id not in self.controller.graph:
                    return
                if btn == "right":
                    self.open_context_menu(target_id, sx, sy)
                elif btn == "left":
                    self.run_command(format_command("view.focus", target_id, open_editor=True), ctx=ctx, toast=False)
                return

            # Revolver chamber clicks (`revolver:<kind>`)
            if rid.startswith("revolver:"):
                kind = rid[len("revolver:") :]
                if btn == "right":
                    node = self._chamber_node(kind)
                    if node is not None:
                        self.open_context_menu(node.id, sx, sy)
                elif btn == "left":
                    if kind == "score" and not self._scores():
                        ph = self._active_phrase()
                        vc = self._active_voice()
                        self.run_command(
                            format_command(
                                "score.create",
                                name="Full Score",
                                phrase=(ph.id if ph else None),
                                voice=(vc.id if vc else None),
                                clef="auto",
                            ),
                            ctx=ctx,
                        )
                    else:
                        self.run_command(format_command("focus.kind", kind, open_editor=True), ctx=ctx, toast=False)
                return

            if rid.startswith("crumb:"):
                target_id = rid[len("crumb:") :]
                if target_id not in self.controller.graph:
                    return
                if btn == "right":
                    self.open_context_menu(target_id, sx, sy)
                elif btn == "left":
                    self.run_command(
                        format_command("view.focus", target_id, open_editor=True),
                        ctx=ctx,
                        toast=False,
                    )
                return

            if rid.startswith("card:"):
                target_id = rid[len("card:") :]
                if target_id not in self.controller.graph:
                    return
                self._hook_node_selected(target_id)
                if btn == "right":
                    self.open_context_menu(target_id, sx, sy)
                elif btn == "left" and clicks >= 2:
                    self.run_command(format_command("view.focus", target_id, open_editor=True), ctx=ctx, toast=False)
                return

            if rid == "piano_roll_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._pr_hscroll_drag = True
                    self._hscroll_from_local_x(float(loc[0]))
                return

            if rid == "track_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._tr_hscroll_drag = True
                    self._tr_hscroll_from_local_x(float(loc[0]))
                return

            if rid == "track_vscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._tr_vscroll_drag = True
                    self._tr_vscroll_from_local_y(float(loc[1]))
                return

            if rid == "curve_canvas":
                self._context_menu = None
                loc = ev.get("local")
                if not isinstance(loc, list) or len(loc) < 2:
                    return
                self._handle_curve_pointer_down(ctx, float(loc[0]), float(loc[1]), btn)
                return

            if rid == "track_ruler":
                self._context_menu = None
                loc = ev.get("local")
                if not isinstance(loc, list) or len(loc) < 2:
                    return
                shift_h = bool((ev.get("modifiers") or {}).get("shift"))
                self._handle_track_ruler_pointer_down(ctx, float(loc[0]), float(loc[1]), btn, shift_held=shift_h)
                return

            if rid == "track_timeline":
                self._context_menu = None
                loc = ev.get("local")
                if not isinstance(loc, list) or len(loc) < 2:
                    return
                shift_h = bool((ev.get("modifiers") or {}).get("shift"))
                self._handle_track_pointer_down(ctx, float(loc[0]), float(loc[1]), btn, sx, sy, shift_held=shift_h)
                return

            if rid.startswith("mix_sel:"):
                self._context_menu = None
                target_id = rid[len("mix_sel:") :]
                if btn == "right":
                    actual = (self._active_mix_board().id if self._active_mix_board() else "") if target_id == "__master__" else target_id
                    if actual in self.controller.graph:
                        self.open_context_menu(actual, sx, sy)
                elif btn == "left":
                    self.selected_mixer_channel_id = target_id
                    bd = self._active_mix_board()
                    if target_id != "__master__" and bd is not None and bd.is_editable:
                        ch_ids = [str(x) for x in (bd.payload.get("channel_ids") or [])]
                        if target_id in ch_ids:
                            self._mixer_drag = {
                                "kind": "channel_reorder",
                                "board_id": bd.id,
                                "channel_id": target_id,
                                "start_x": sx,
                                "orig_idx": ch_ids.index(target_id),
                                "last_idx": ch_ids.index(target_id),
                            }
                return

            if rid.startswith("fader:"):
                self._context_menu = None
                target_id = rid[len("fader:") :]
                if target_id not in self.controller.graph:
                    return
                node = self.controller.graph.get(target_id)
                if btn == "right":
                    gnid = str(node.payload.get("gain_node_id") or target_id)
                    if gnid in self.controller.graph:
                        self.open_context_menu(gnid, sx, sy)
                    return
                loc = ev.get("local")
                rect = self._mixer_fader_rects.get(target_id)
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2 and rect is not None:
                    self.selected_mixer_channel_id = "__master__" if node.kind == "mix_board" else target_id
                    if clicks >= 2:
                        self.run_command(format_command("mixer.set_gain", target_id, 0.0), ctx=ctx, toast=False)
                        return
                    db = self._fader_local_y_to_db(float(loc[1]), rect[3])
                    self._mixer_drag = {"kind": "fader", "target_id": target_id, "h": rect[3], "last_val": db}
                    self.run_command(format_command("mixer.set_gain", target_id, db), ctx=ctx, toast=False)
                return

            if rid.startswith("pan:"):
                self._context_menu = None
                target_id = rid[len("pan:") :]
                if target_id not in self.controller.graph:
                    return
                node = self.controller.graph.get(target_id)
                if btn == "right":
                    pnid = str(node.payload.get("pan_node_id") or target_id)
                    if pnid in self.controller.graph:
                        self.open_context_menu(pnid, sx, sy)
                    return
                loc = ev.get("local")
                rect = self._mixer_pan_rects.get(target_id)
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1 and rect is not None:
                    self.selected_mixer_channel_id = target_id
                    if clicks >= 2:
                        self.run_command(format_command("mixer.set_pan", target_id, 0.0), ctx=ctx, toast=False)
                        return
                    pan = self._pan_local_x_to_val(float(loc[0]), rect[2])
                    self._mixer_drag = {"kind": "pan", "target_id": target_id, "w": rect[2], "last_val": pan}
                    self.run_command(format_command("mixer.set_pan", target_id, pan), ctx=ctx, toast=False)
                return

            if rid.startswith("send:"):
                self._context_menu = None
                parts = rid.split(":", 2)
                if len(parts) != 3:
                    return
                ch_id, send_id = parts[1], parts[2]
                if ch_id not in self.controller.graph:
                    return
                ch_n = self.controller.graph.get(ch_id)
                sends = ch_n.payload.get("sends") if isinstance(ch_n.payload.get("sends"), list) else []
                s_obj = next((s for s in sends if s.get("send_id") == send_id), None)
                if btn == "right":
                    lnid = str((s_obj or {}).get("level_node_id") or ch_id)
                    if lnid in self.controller.graph:
                        self.open_context_menu(lnid, sx, sy)
                    return
                loc = ev.get("local")
                rect = self._mixer_send_rects.get((ch_id, send_id))
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1 and rect is not None:
                    self.selected_mixer_channel_id = ch_id
                    lvl = round(max(0.0, min(1.0, float(loc[0]) / max(1.0, rect[2]))), 2)
                    self._mixer_drag = {"kind": "send", "target_id": ch_id, "send_id": send_id, "w": rect[2], "last_val": lvl}
                    self.run_command(format_command("mixer.set_send", ch_id, send_id=send_id, level=lvl), ctx=ctx, toast=False)
                return

            if rid.startswith("lab_pal_play:"):
                self._context_menu = None
                pid = rid.split(":", 1)[1]
                if btn == "left" and pid in self.controller.graph:
                    was_same = self.is_playing and self.play_mode == "melody" and self.selected_phrase_id == pid
                    self.selected_phrase_id = pid
                    if was_same:
                        self.stop_playback()
                    else:
                        self._start_playback(mode="melody")
                    self._render_studio(ctx)
                return

            if rid.startswith("lab_pal_add:"):
                self._context_menu = None
                pid = rid.split(":", 1)[1]
                if btn == "left" and pid in self.controller.graph:
                    bd = self._ensure_editable_lab_board(ctx)
                    if bd is not None and pid != bd.id:
                        res = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                        if res.ok and res.data.get("block_id"):
                            self._lab_selected_block_id = str(res.data["block_id"])
                            self._render_studio(ctx)
                return

            if rid.startswith("lab_pal_row:"):
                self._context_menu = None
                pid = rid.split(":", 1)[1]
                if pid in self.controller.graph:
                    if btn == "right":
                        self.open_context_menu(pid, sx, sy)
                        self._render_studio(ctx)
                    elif btn == "left":
                        now_ts = time.monotonic()
                        is_dbl = (self._lab_last_click_blk == f"pal:{pid}") and ((now_ts - self._lab_last_click_ts) < 0.38)
                        self._lab_last_click_blk = f"pal:{pid}"
                        self._lab_last_click_ts = now_ts
                        if is_dbl:
                            self.run_command(format_command("view.focus", pid, open_editor=True), ctx=ctx, toast=False)
                return

            if rid == "lab_vscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._lab_vscroll_drag = True
                    self._lab_vscroll_from_local_y(ctx, float(loc[1]))
                return

            if rid == "lab_hscroll":
                self._context_menu = None
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._lab_hscroll_drag = True
                    self._lab_hscroll_from_local_x(ctx, float(loc[0]))
                return

            if rid == "lab_board":
                self._context_menu = None
                self._handle_lab_board_pointer_down(ctx, ev, btn, sx, sy)
                return

            if rid.startswith("fx_bar:"):
                self._context_menu = None
                parts = rid.split(":", 2)
                if len(parts) == 3 and btn == "left":
                    mi_i, pi_i = int(parts[1]), int(parts[2])
                    meta = self._fx_bar_meta.get((mi_i, pi_i))
                    loc = ev.get("local")
                    if meta is not None and isinstance(loc, list) and len(loc) >= 1:
                        fid, pkey, lo, hi, step_v, bar_w = meta
                        frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, bar_w)))
                        raw_v = lo + frac * (hi - lo)
                        if step_v > 0.0:
                            raw_v = round(raw_v / step_v) * step_v
                        val = max(lo, min(hi, round(raw_v, 3)))
                        self._mixer_drag = {
                            "kind": "fx_bar",
                            "target_id": fid,
                            "mod_idx": mi_i,
                            "param_key": pkey,
                            "lo": lo,
                            "hi": hi,
                            "step": step_v,
                            "w": bar_w,
                            "last_val": val,
                        }
                        self._stage_fx_slider_change(fid, mi_i, pkey, val, ctx=ctx)
                        self._render_studio(ctx)
                return

            if rid == "step_grid":
                self._context_menu = None
                loc = ev.get("local")
                phrase = self._active_phrase()
                voice = self._active_voice()
                if not isinstance(loc, list) or len(loc) < 2 or phrase is None:
                    return
                lanes = self._step_sequencer_lanes(phrase, voice)
                if not lanes:
                    return
                lx, ly = float(loc[0]), float(loc[1])
                col_w = max(8.0, self._step_col_w)
                row_h = max(8.0, self._step_row_h)
                ts = self._phrase_time_sig(phrase)
                bpb = beats_per_bar(ts)
                n_steps = steps_per_bar(ts)
                sub_steps = max(1, int(round(beat_subdivision(ts) / 0.25)))
                step_idx = int(lx // col_w)
                row_idx = int(ly // row_h)
                if not (0 <= step_idx < n_steps and 0 <= row_idx < len(lanes)):
                    return
                pitch = int(lanes[row_idx][0])
                beat = round(self.step_bar_idx * bpb + step_idx * 0.25, 4)
                if not phrase.is_editable:
                    self.toast = "Derived phrase is read-only — click Thaw first"
                    return
                if btn == "right":
                    self.run_command(format_command("step.toggle", phrase.id, pitch=pitch, beat=beat, cycle=False), ctx=ctx, toast=False)
                elif btn == "left":
                    def_vel = 114 if (step_idx % sub_steps == 0) else 104
                    res = self.run_command(
                        format_command("step.toggle", phrase.id, pitch=pitch, beat=beat, dur=0.25, vel=def_vel, cycle=True),
                        ctx=ctx,
                        toast=False,
                    )
                    if res.ok and res.data.get("action") != "off" and self.audio is not None:
                        v_aud = max(0.25, min(1.0, float(res.data.get("velocity", 104)) / 127.0))
                        self.audio.audition_note(pitch, velocity=v_aud, duration_sec=0.22)
                return

            if rid.startswith("step_row:"):
                self._context_menu = None
                phrase = self._active_phrase()
                voice = self._active_voice()
                lanes = self._step_sequencer_lanes(phrase, voice)
                try:
                    ridx = int(rid.split(":", 1)[1])
                except ValueError:
                    return
                if 0 <= ridx < len(lanes) and btn == "left" and self.audio is not None:
                    self.audio.audition_note(int(lanes[ridx][0]), velocity=0.88, duration_sec=0.28)
                return

            if rid.startswith("step_clear:"):
                self._context_menu = None
                phrase = self._active_phrase()
                voice = self._active_voice()
                lanes = self._step_sequencer_lanes(phrase, voice)
                try:
                    ridx = int(rid.split(":", 1)[1])
                except ValueError:
                    return
                if phrase is not None and phrase.is_editable and 0 <= ridx < len(lanes) and btn == "left":
                    self.run_command(
                        format_command("step.clear_row", phrase.id, pitch=int(lanes[ridx][0]), bar=self.step_bar_idx),
                        ctx=ctx,
                        toast=False,
                    )
                return

            if rid == "phrase_score_canvas":
                self._context_menu = None
                phrase = self._active_phrase()
                sout = self._phrase_score_out
                eng = self._phrase_score_engraved
                if phrase is None or sout is None or eng is None:
                    return
                nh = sout.hit_note(sx, sy)
                if btn == "right":
                    if nh is not None and phrase.is_editable:
                        self.selected_note_indices.clear()
                        self.run_command(format_command("note.delete", phrase.id, idx=nh.source_note_idx), ctx=ctx, toast=False)
                    elif nh is None:
                        self.open_context_menu(phrase.id, sx, sy)
                    return
                if btn != "left":
                    return
                if nh is not None:
                    self.selected_note_indices = {nh.source_note_idx}
                    if self.audio is not None:
                        self.audio.audition_note(nh.pitch, velocity=0.85, duration_sec=0.28)
                    if phrase.is_editable:
                        self._score_drag = {
                            "target": "phrase",
                            "phrase_id": phrase.id,
                            "note_index": nh.source_note_idx,
                            "last_beat": nh.abs_beat,
                            "last_pitch": nh.pitch,
                            "out": sout,
                            "engraved": eng,
                        }
                    return
                if not phrase.is_editable:
                    ctx.toast("Derived phrase is read-only — click Thaw first")
                    return
                mapped = sout.screen_to_beat_and_midi(sx, sy, eng)
                if mapped is None:
                    return
                raw_b, midi_p, _step = mapped
                snapped_b = self._snap(raw_b)
                dur = self._effective_score_note_dur()
                res = self.run_command(
                    format_command("note.add", phrase.id, beat=snapped_b, dur=dur, pitch=midi_p, vel=96),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    new_idx = int(res.data.get("index", 0))
                    self.selected_note_indices = {new_idx}
                    if self.audio is not None:
                        self.audio.audition_note(midi_p, velocity=0.85, duration_sec=0.28)
                return

            if rid == "score_hscroll":
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 1:
                    self._sc_hscroll_drag = True
                    total_b = self._score_total_beats(self._active_score())
                    vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
                    max_l = max(0.0, total_b - vis_b + 1.0)
                    frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, self._sc_shared_measure_w)))
                    self._set_sc_left_beat(frac * max_l)
                return

            if rid == "score_vscroll":
                loc = ev.get("local")
                if btn == "left" and isinstance(loc, list) and len(loc) >= 2:
                    self._sc_vscroll_drag = True
                    vis_h = max(80.0, self._sc_rect[3] - SC_HSCROLL_H)
                    frac = max(0.0, min(1.0, float(loc[1]) / max(1.0, vis_h)))
                    self._set_sc_scroll_y(frac * self._sc_max_scroll_y())
                return

            if rid.startswith("sc_staff_row:"):
                sid = rid[len("sc_staff_row:") :]
                sc_node = self._active_score()
                self._sc_selected_staff_id = sid
                if btn == "right" and sc_node is not None:
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    pid = str(st.get("phrase_id", "")) if st else ""
                    if pid and pid in self.controller.graph:
                        self.open_context_menu(pid, sx, sy)
                return

            if rid.startswith("sc_staff_mute:"):
                sid = rid[len("sc_staff_mute:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    if st is not None:
                        self.run_command(format_command("score.update_staff", sc_node.id, sid, mute=not bool(st.get("mute"))), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_solo:"):
                sid = rid[len("sc_staff_solo:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    if st is not None:
                        self.run_command(format_command("score.update_staff", sc_node.id, sid, solo=not bool(st.get("solo"))), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_up:"):
                sid = rid[len("sc_staff_up:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    self.run_command(format_command("score.move_staff", sc_node.id, sid, delta=-1), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_down:"):
                sid = rid[len("sc_staff_down:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    self.run_command(format_command("score.move_staff", sc_node.id, sid, delta=1), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_open:"):
                sid = rid[len("sc_staff_open:") :]
                sc_node = self._active_score()
                if sc_node is not None and btn == "left":
                    st = next((s for s in (sc_node.payload.get("staves") or ()) if str(s.get("staff_id")) == sid), None)
                    pid = str(st.get("phrase_id", "")) if st else ""
                    if pid and pid in self.controller.graph:
                        self.run_command(format_command("view.focus", pid, open_editor=True), ctx=ctx, toast=False)
                return

            if rid.startswith("sc_staff_del:"):
                sid = rid[len("sc_staff_del:") :]
                sc_node = self._active_score()
                if sc_node is not None and sc_node.is_editable and btn == "left":
                    self.run_command(format_command("score.remove_staff", sc_node.id, sid), ctx=ctx, toast=False)
                    if self._sc_selected_staff_id == sid:
                        self._sc_selected_staff_id = None
                return

            if rid == "score_canvas":
                self._context_menu = None
                sc_node = self._active_score()
                if sc_node is None:
                    return
                # Find which staff row `(sx, sy)` falls into
                row_hit = next(
                    (sr for sr in self._sc_staff_renders if sr["top_y"] <= sy <= sr["top_y"] + sr["height"]),
                    None,
                )
                if row_hit is None:
                    return
                self._sc_selected_staff_id = str(row_hit["staff_id"])
                pid = str(row_hit["phrase_id"])
                if pid not in self.controller.graph:
                    return
                pnode = self.controller.graph.get(pid)
                sout: StaffRenderOutput = row_hit["out"]
                eng: EngravedStaff = row_hit["engraved"]
                nh = sout.hit_note(sx, sy)
                if btn == "right":
                    if nh is not None and pnode.is_editable:
                        self.run_command(format_command("note.delete", pnode.id, idx=nh.source_note_idx), ctx=ctx, toast=False)
                    else:
                        self.open_context_menu(pnode.id, sx, sy)
                    return
                if btn != "left":
                    return
                if nh is not None:
                    self.selected_note_indices = {nh.source_note_idx}
                    if self.audio is not None:
                        self.audio.audition_note(nh.pitch, velocity=0.85, duration_sec=0.28)
                    if pnode.is_editable:
                        self._score_drag = {
                            "target": "score",
                            "phrase_id": pnode.id,
                            "note_index": nh.source_note_idx,
                            "last_beat": nh.abs_beat,
                            "last_pitch": nh.pitch,
                            "out": sout,
                            "engraved": eng,
                        }
                    else:
                        ctx.toast("Derived phrase is read-only — click Thaw to hand-edit")
                    return
                if not pnode.is_editable:
                    ctx.toast("Derived phrase is read-only — click Thaw to hand-edit")
                    return
                mapped = sout.screen_to_beat_and_midi(sx, sy, eng)
                if mapped is None:
                    return
                raw_b, midi_p, _step = mapped
                snapped_b = self._snap(raw_b)
                dur = self._effective_score_note_dur()
                res = self.run_command(
                    format_command("note.add", pnode.id, beat=snapped_b, dur=dur, pitch=midi_p, vel=96),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self.selected_note_indices = {int(res.data.get("index", 0))}
                    if self.audio is not None:
                        self.audio.audition_note(midi_p, velocity=0.85, duration_sec=0.28)
                return

            if rid == "pr_grid_badge":
                self._context_menu = None
                self._pr_grid_sel = None
                self._render_studio(ctx)
                return

            if rid == "pr_grid_ruler":
                self._context_menu = None
                phrase = self._active_phrase()
                loc = ev.get("local")
                if phrase is None or not isinstance(loc, list) or len(loc) < 1:
                    return
                lx_r = float(loc[0])
                total_b = self._pr_total_beats()
                raw_b = max(0.0, min(total_b, self.pr_left_beat + lx_r / max(12.0, self.pr_px_per_beat)))
                beat_i = min(max(0.0, math.floor(raw_b)), max(0.0, total_b - 1.0))
                rg = normalize_rhythm_grid(phrase.metadata.get("rhythm_grid"))

                # Right-click a beat on the Grid Ruler cycles `÷3 -> ÷5 -> Sw66 -> Clear` in 1 click!
                if btn == "right":
                    cur_sp = next((sp for sp in rg["spans"] if sp["start"] <= raw_b + 1e-3 and raw_b < sp["end"] + 1e-3), None)
                    if cur_sp is None:
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{beat_i:g}:{beat_i + 1.0:g}", div=3), ctx=ctx, toast=False)
                    elif int(cur_sp["div"]) == 3 and not cur_sp.get("ratios"):
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{cur_sp['start']:g}:{cur_sp['end']:g}", div=5), ctx=ctx, toast=False)
                    elif int(cur_sp["div"]) == 5 and not cur_sp.get("ratios"):
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{cur_sp['start']:g}:{cur_sp['end']:g}", div=2, ratios="2,1"), ctx=ctx, toast=False)
                    else:
                        self.run_command(format_command("phrase.set_grid", phrase.id, clear_span=f"{cur_sp['start']:g}:{cur_sp['end']:g}"), ctx=ctx, toast=False)
                    return

                if btn != "left":
                    return

                # Check if user grabbed the internal divider handle of an existing 2-way weighted/swing span
                for sp in rg["spans"]:
                    if int(sp["div"]) == 2 and sp.get("ratios") and len(sp["ratios"]) == 2:
                        r0, r1 = float(sp["ratios"][0]), float(sp["ratios"][1])
                        split_b = float(sp["start"]) + (float(sp["end"]) - float(sp["start"])) * (r0 / max(1e-6, r0 + r1))
                        div_lx = (split_b - self.pr_left_beat) * self.pr_px_per_beat
                        if abs(lx_r - div_lx) <= 8.0:
                            self._pr_grid_sel = (float(sp["start"]), float(sp["end"]))
                            self._pr_grid_drag = {
                                "kind": "swing_div",
                                "start": float(sp["start"]),
                                "end": float(sp["end"]),
                                "last_pct": int(round(100.0 * r0 / max(1e-6, r0 + r1))),
                            }
                            return

                # Otherwise start selecting a beat/span range `[s0, s1)` on the Grid Ruler!
                self._pr_grid_sel = (beat_i, min(total_b, beat_i + 1.0))
                self._pr_grid_drag = {"kind": "span_sel", "anchor": beat_i}
                self._render_studio(ctx)
                return

            if rid != "piano_roll":
                self._context_menu = None
                return

            self._context_menu = None
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            lx, ly = float(loc[0]), float(loc[1])
            mods = ev.get("modifiers") or {}
            shift_held = bool(mods.get("shift"))
            phrase = self._active_phrase()
            if phrase is None:
                return
            notes = [dict(n) for n in (phrase.payload.get("notes") or [])]

            # Left piano keyboard rail: instant audition
            if lx < KEY_RAIL_W:
                _, pitch = self._local_to_beat_pitch(KEY_RAIL_W + 4.0, ly)
                if self.audio is not None:
                    self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.35)
                return

            hit = self._hit_test_note(notes, lx, ly)
            if btn == "right":
                if hit is not None and phrase.is_editable:
                    self.selected_note_indices.clear()
                    self.run_command(format_command("note.delete", phrase.id, idx=hit[0]), ctx=ctx, toast=False)
                elif hit is None:
                    # Right-click empty piano roll opens Phrase NodeContextMenu!
                    self.open_context_menu(phrase.id, sx, sy)
                return

            if btn != "left":
                return

            if hit is not None:
                idx, mode = hit
                if shift_held:
                    if idx in self.selected_note_indices:
                        self.selected_note_indices.discard(idx)
                    else:
                        self.selected_note_indices.add(idx)
                    return
                if idx not in self.selected_note_indices:
                    self.selected_note_indices = {idx}
                nt = notes[idx]
                beat, pitch = self._local_to_beat_pitch(lx, ly)
                if mode in ("slide_in", "slide_out"):
                    sl_sh = find_note_shell(nt.get("shells"), "slide") or {}
                    self._active_shell_type = "slide"
                    self._pr_drag = {
                        "mode": mode,
                        "note_index": idx,
                        "orig_start": float(nt.get("start_beat", 0.0)),
                        "orig_dur": _note_dur(nt),
                        "orig_pitch": int(nt.get("pitch", 60)),
                        "start_lx": lx,
                        "orig_in_st": float(sl_sh.get("in_st", -2.0)),
                        "orig_in_beats": float(sl_sh.get("in_beats", 0.25)),
                        "orig_out_st": float(sl_sh.get("out_st", 0.0)),
                        "orig_out_beats": float(sl_sh.get("out_beats", 0.25)),
                        "last_st": float(sl_sh.get("in_st", -2.0) if mode == "slide_in" else sl_sh.get("out_st", 0.0)),
                        "last_beats": float(sl_sh.get("in_beats", 0.25) if mode == "slide_in" else sl_sh.get("out_beats", 0.25)),
                    }
                    return
                if mode == "move" and len(self.selected_note_indices) > 1:
                    self._pr_drag = {
                        "mode": "move_group",
                        "indices": sorted(self.selected_note_indices),
                        "start_beat": beat,
                        "start_pitch": pitch,
                        "applied_db": 0.0,
                        "applied_dp": 0,
                    }
                else:
                    self._pr_drag = {
                        "mode": mode,
                        "note_index": idx,
                        "orig_start": float(nt.get("start_beat", 0.0)),
                        "orig_dur": _note_dur(nt),
                        "orig_pitch": int(nt.get("pitch", 60)),
                        "start_beat": beat,
                        "last_pitch": int(nt.get("pitch", 60)),
                        "last_start": float(nt.get("start_beat", 0.0)),
                        "last_dur": _note_dur(nt),
                    }
                if self.audio is not None:
                    self.audio.audition_note(int(nt.get("pitch", 60)), velocity=0.8, duration_sec=0.25)
                return

            # Shift + Drag on empty Piano Roll grid starts a marquee multi-selection box!
            if shift_held:
                self._pr_marquee = {"x0": lx, "y0": ly, "x1": lx, "y1": ly}
                self.selected_note_indices.clear()
                return

            # Empty grid click: add note through CommandBus (enforcing Phrase Mask when active — `SPEC-037`)
            if not phrase.is_editable:
                ctx.toast("Phrase is derived/immutable — right-click or click Thaw to edit")
                return
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            snapped_beat = self._snap(beat, phrase)
            dur = self._cell_dur(snapped_beat, phrase)
            mask_node = self._active_mask_phrase(phrase)
            if mask_node is not None and self._active_mask_enforced(phrase):
                if not phrase_mask_is_allowed(mask_node.payload, snapped_beat, pitch):
                    ctx.toast("Blocked by Phrase Mask — click Free to place non-chord tones")
                    return
                max_d = phrase_mask_max_dur(mask_node.payload, snapped_beat, pitch, dur)
                if max_d >= 0.125:
                    dur = min(dur, max_d)
            res = self.run_command(
                format_command("note.add", phrase.id, beat=snapped_beat, dur=dur, pitch=pitch, vel=96),
                ctx=ctx,
                toast=False,
            )
            if not res.ok:
                return
            new_idx = int(res.data.get("index", len(notes)))
            self.selected_note_indices = {new_idx}
            if self.audio is not None:
                self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.3)
            self._pr_drag = {
                "mode": "move",
                "note_index": new_idx,
                "orig_start": snapped_beat,
                "orig_dur": dur,
                "orig_pitch": pitch,
                "start_beat": beat,
                "last_pitch": pitch,
                "last_start": snapped_beat,
                "last_dur": dur,
            }

        @nb.on_event("pointer_move")
        def _on_pointer_move(ctx: Any, ev: dict[str, Any]) -> None:
            if self.recorder.is_recording:
                scr_m = ev.get("screen")
                if isinstance(scr_m, list) and len(scr_m) >= 2:
                    self.recorder.record_cursor(float(scr_m[0]), float(scr_m[1]), clicked=False)
            if self._sc_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    total_b = self._score_total_beats(self._active_score())
                    vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
                    max_l = max(0.0, total_b - vis_b + 1.0)
                    frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, self._sc_shared_measure_w)))
                    self._set_sc_left_beat(frac * max_l)
                return
            if self._sc_vscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    vis_h = max(80.0, self._sc_rect[3] - SC_HSCROLL_H)
                    frac = max(0.0, min(1.0, float(loc[1]) / max(1.0, vis_h)))
                    self._set_sc_scroll_y(frac * self._sc_max_scroll_y())
                return
            if self._score_drag and ev.get("dragging"):
                scr = ev.get("screen")
                if isinstance(scr, list) and len(scr) >= 2:
                    sout: StaffRenderOutput = self._score_drag["out"]
                    eng: EngravedStaff = self._score_drag["engraved"]
                    mapped = sout.screen_to_beat_and_midi(float(scr[0]), float(scr[1]), eng)
                    if mapped is not None:
                        raw_b, midi_p, _step = mapped
                        new_b = self._snap(raw_b)
                        if abs(new_b - float(self._score_drag["last_beat"])) > 1e-6 or midi_p != int(self._score_drag["last_pitch"]):
                            prev_p = int(self._score_drag["last_pitch"])
                            self._score_drag["last_beat"] = new_b
                            self._score_drag["last_pitch"] = midi_p
                            self.run_command(
                                format_command(
                                    "note.move",
                                    str(self._score_drag["phrase_id"]),
                                    idx=int(self._score_drag["note_index"]),
                                    beat=new_b,
                                    pitch=midi_p,
                                ),
                                ctx=ctx,
                                toast=False,
                            )
                            if midi_p != prev_p and self.audio is not None:
                                self.audio.audition_note(midi_p, velocity=0.82, duration_sec=0.22)
                return
            if self._pr_grid_drag and ev.get("dragging"):
                loc = ev.get("local")
                phrase = self._active_phrase()
                if phrase is not None and isinstance(loc, list) and len(loc) >= 1:
                    lx_r = float(loc[0])
                    total_b = self._pr_total_beats()
                    raw_b = max(0.0, min(total_b, self.pr_left_beat + lx_r / max(12.0, self.pr_px_per_beat)))
                    if self._pr_grid_drag["kind"] == "swing_div":
                        s0 = float(self._pr_grid_drag["start"])
                        s1 = float(self._pr_grid_drag["end"])
                        frac = max(0.50, min(0.75, (raw_b - s0) / max(0.1, s1 - s0)))
                        pct = int(round(frac * 100.0))
                        if pct != int(self._pr_grid_drag["last_pct"]):
                            self._pr_grid_drag["last_pct"] = pct
                            self.run_command(
                                format_command("phrase.set_grid", phrase.id, span=f"{s0:g}:{s1:g}", div=2, ratios=f"{pct},{100 - pct}"),
                                ctx=ctx,
                                toast=False,
                            )
                    else:
                        anc = float(self._pr_grid_drag["anchor"])
                        cur_bi = min(max(0.0, math.floor(raw_b)), max(0.0, total_b - 1.0))
                        self._pr_grid_sel = (min(anc, cur_bi), min(total_b, max(anc, cur_bi) + 1.0))
                        self._render_studio(ctx)
                return
            if self._pr_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._hscroll_from_local_x(float(loc[0]))
                return
            if self._tr_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._tr_hscroll_from_local_x(float(loc[0]))
                return
            if self._tr_vscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._tr_vscroll_from_local_y(float(loc[1]))
                return
            if self._mixer_drag and ev.get("dragging"):
                if self._mixer_drag["kind"] == "channel_reorder":
                    scr = ev.get("screen")
                    if isinstance(scr, list) and len(scr) >= 1:
                        delta_slots = int(round((float(scr[0]) - float(self._mixer_drag["start_x"])) / 137.0))
                        bd = self.controller.graph.get(str(self._mixer_drag["board_id"])) if str(self._mixer_drag["board_id"]) in self.controller.graph else None
                        if bd is not None and bd.is_editable:
                            ch_ids = list(bd.payload.get("channel_ids") or [])
                            new_idx = max(0, min(len(ch_ids) - 1, int(self._mixer_drag["orig_idx"]) + delta_slots))
                            if new_idx != int(self._mixer_drag["last_idx"]):
                                self._mixer_drag["last_idx"] = new_idx
                                self.run_command(
                                    format_command("mixer.move_channel", bd.id, str(self._mixer_drag["channel_id"]), index=new_idx),
                                    ctx=ctx,
                                    toast=False,
                                )
                    return
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    tid = str(self._mixer_drag["target_id"])
                    if self._mixer_drag["kind"] == "fader":
                        db = self._fader_local_y_to_db(float(loc[1]), float(self._mixer_drag["h"]))
                        if abs(db - float(self._mixer_drag["last_val"])) >= 0.4:
                            self._mixer_drag["last_val"] = db
                            self.run_command(format_command("mixer.set_gain", tid, db), ctx=ctx, toast=False)
                    elif self._mixer_drag["kind"] == "fx_bar":
                        lo_v = float(self._mixer_drag["lo"])
                        hi_v = float(self._mixer_drag["hi"])
                        step_v = float(self._mixer_drag["step"])
                        frac = max(0.0, min(1.0, float(loc[0]) / max(1.0, float(self._mixer_drag["w"]))))
                        raw_v = lo_v + frac * (hi_v - lo_v)
                        if step_v > 0.0:
                            raw_v = round(raw_v / step_v) * step_v
                        val = max(lo_v, min(hi_v, round(raw_v, 3)))
                        if abs(val - float(self._mixer_drag["last_val"])) >= max(1e-4, step_v * 0.25):
                            self._mixer_drag["last_val"] = val
                            self._stage_fx_slider_change(
                                str(self._mixer_drag["target_id"]),
                                int(self._mixer_drag["mod_idx"]),
                                str(self._mixer_drag["param_key"]),
                                val,
                                ctx=ctx,
                            )
                            self._render_studio(ctx)
                    elif self._mixer_drag["kind"] == "send":
                        lvl = round(max(0.0, min(1.0, float(loc[0]) / max(1.0, float(self._mixer_drag["w"])))), 2)
                        if abs(lvl - float(self._mixer_drag["last_val"])) >= 0.03:
                            self._mixer_drag["last_val"] = lvl
                            self.run_command(
                                format_command("mixer.set_send", tid, send_id=str(self._mixer_drag["send_id"]), level=lvl),
                                ctx=ctx,
                                toast=False,
                            )
                    else:
                        pan = self._pan_local_x_to_val(float(loc[0]), float(self._mixer_drag["w"]))
                        if abs(pan - float(self._mixer_drag["last_val"])) >= 0.04:
                            self._mixer_drag["last_val"] = pan
                            self.run_command(format_command("mixer.set_pan", tid, pan), ctx=ctx, toast=False)
                return
            if self._lab_vscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._lab_vscroll_from_local_y(ctx, float(loc[1]))
                return
            if self._lab_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._lab_hscroll_from_local_x(ctx, float(loc[0]))
                return
            if self._lab_drag is not None and ev.get("dragging"):
                self._handle_lab_board_pointer_move(ctx, ev)
                return
            if self.view_mode == "lab" and self._lab_tool == "cut" and self._lab_drag is None:
                if ev.get("region_id") == "lab_board" and self._lab_board_out is not None:
                    self._update_lab_cut_hover(ctx, ev)
                elif self._lab_cut_hover_beat is not None:
                    self._lab_cut_hover_beat = None
                    self._lab_cut_hover_block_id = None
                    self._render_studio(ctx)
                return
            if self._curve_drag and ev.get("dragging") and ev.get("region_id") == "curve_canvas":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._handle_curve_pointer_move(ctx, float(loc[0]), float(loc[1]))
                return
            if self._tr_ruler_drag and ev.get("dragging") and ev.get("region_id") == "track_ruler":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._handle_track_ruler_pointer_move(ctx, float(loc[0]))
                return
            if self._tr_marquee and ev.get("dragging") and ev.get("region_id") == "track_timeline":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._tr_marquee["x1"] = float(loc[0])
                    self._tr_marquee["y1"] = float(loc[1])
                    self._update_track_marquee_selection()
                return
            if self._tr_drag and ev.get("dragging") and ev.get("region_id") == "track_timeline":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._handle_track_pointer_move(ctx, float(loc[0]), float(loc[1]))
                return
            if self._pr_marquee and ev.get("dragging") and ev.get("region_id") == "piano_roll":
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 2:
                    self._pr_marquee["x1"] = float(loc[0])
                    self._pr_marquee["y1"] = float(loc[1])
                    self._update_marquee_selection()
                return
            if not ev.get("dragging") or ev.get("region_id") != "piano_roll" or not self._pr_drag:
                return
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable:
                return
            lx, ly = float(loc[0]), float(loc[1])
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            mode = str(self._pr_drag["mode"])
            if mode == "move_group":
                raw_db = self._snap(beat - float(self._pr_drag["start_beat"])) if beat >= float(self._pr_drag["start_beat"]) else -self._snap(float(self._pr_drag["start_beat"]) - beat)
                raw_dp = pitch - int(self._pr_drag["start_pitch"])
                step_db = raw_db - float(self._pr_drag["applied_db"])
                step_dp = raw_dp - int(self._pr_drag["applied_dp"])
                if abs(step_db) > 1e-6 or step_dp != 0:
                    mask_node = self._active_mask_phrase(phrase)
                    if mask_node is not None and self.pr_mask_enforce:
                        cur_notes = list(phrase.payload.get("notes") or [])
                        all_ok = True
                        for ni in self._pr_drag["indices"]:
                            if 0 <= ni < len(cur_notes):
                                nb_t = max(0.0, float(cur_notes[ni].get("start_beat", 0.0)) + step_db)
                                np_t = max(0, min(127, int(cur_notes[ni].get("pitch", 60)) + step_dp))
                                if not phrase_mask_is_allowed(mask_node.payload, nb_t, np_t):
                                    all_ok = False
                                    break
                        if not all_ok:
                            return
                    self._pr_drag["applied_db"] = raw_db
                    self._pr_drag["applied_dp"] = raw_dp
                    idx_s = ",".join(str(i) for i in self._pr_drag["indices"])
                    self.run_command(
                        format_command("note.move_many", phrase.id, indices=idx_s, dbeat=step_db, dpitch=step_dp),
                        ctx=ctx,
                        toast=False,
                    )
                return
            idx = int(self._pr_drag["note_index"])
            if mode in ("slide_in", "slide_out"):
                grid_h = self._pr_grid_h()
                row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
                cursor_pitch = float(self.pr_top_pitch) - (ly / row_h - 0.5)
                orig_pitch = int(self._pr_drag["orig_pitch"])
                new_st = round(max(-12.0, min(12.0, cursor_pitch - orig_pitch)) * 2.0) / 2.0
                orig_dur = float(self._pr_drag["orig_dur"])
                orig_start = float(self._pr_drag["orig_start"])
                dx_px = lx - float(self._pr_drag["start_lx"])
                if mode == "slide_in":
                    if abs(dx_px) >= 6.0:
                        new_beats = round(max(0.05, min(orig_dur * 0.85, beat - orig_start)) * 20.0) / 20.0
                    else:
                        new_beats = float(self._pr_drag["orig_in_beats"])
                    if abs(new_st - float(self._pr_drag["last_st"])) > 1e-4 or abs(new_beats - float(self._pr_drag["last_beats"])) > 1e-4:
                        self._pr_drag["last_st"] = new_st
                        self._pr_drag["last_beats"] = new_beats
                        self.run_command(
                            format_command("note.set_slide", phrase.id, idx=idx, in_st=new_st, in_beats=new_beats),
                            ctx=ctx,
                            toast=False,
                        )
                else:
                    orig_end = orig_start + orig_dur
                    if abs(dx_px) >= 6.0:
                        new_beats = round(max(0.05, min(orig_dur * 0.85, orig_end - beat)) * 20.0) / 20.0
                    else:
                        new_beats = float(self._pr_drag["orig_out_beats"])
                    if abs(new_st - float(self._pr_drag["last_st"])) > 1e-4 or abs(new_beats - float(self._pr_drag["last_beats"])) > 1e-4:
                        self._pr_drag["last_st"] = new_st
                        self._pr_drag["last_beats"] = new_beats
                        self.run_command(
                            format_command("note.set_slide", phrase.id, idx=idx, out_st=new_st, out_beats=new_beats),
                            ctx=ctx,
                            toast=False,
                        )
                return
            if mode == "resize":
                orig_s = float(self._pr_drag["orig_start"])
                min_d = min(self.snap_beats, self._cell_dur(orig_s, phrase))
                snapped_end = self._snap(max(orig_s + min_d * 0.5, beat), phrase)
                if snapped_end <= orig_s + 1e-4:
                    snapped_end = orig_s + self._cell_dur(orig_s, phrase)
                new_dur = max(0.0625, round(snapped_end - orig_s, 4))
                mask_node = self._active_mask_phrase(phrase)
                if mask_node is not None and self.pr_mask_enforce:
                    max_d = phrase_mask_max_dur(
                        mask_node.payload,
                        orig_s,
                        int(self._pr_drag["orig_pitch"]),
                        new_dur,
                    )
                    if max_d >= 0.125:
                        new_dur = min(new_dur, max_d)
                if abs(new_dur - float(self._pr_drag["last_dur"])) > 1e-6:
                    self._pr_drag["last_dur"] = new_dur
                    self.run_command(format_command("note.resize", phrase.id, idx=idx, dur=new_dur), ctx=ctx, toast=False)
            else:
                delta_b = beat - float(self._pr_drag["start_beat"])
                new_start = self._snap(max(0.0, float(self._pr_drag["orig_start"]) + delta_b), phrase)
                eff_pitch = pitch
                mask_node = self._active_mask_phrase(phrase)
                if mask_node is not None and self.pr_mask_enforce:
                    if not phrase_mask_is_allowed(mask_node.payload, new_start, eff_pitch):
                        snapped_p = phrase_mask_nearest_pitch(mask_node.payload, new_start, eff_pitch)
                        if snapped_p is None:
                            return
                        if eff_pitch == int(self._pr_drag["last_pitch"]) and abs(new_start - float(self._pr_drag["last_start"])) > 1e-6:
                            return
                        eff_pitch = snapped_p
                if abs(new_start - float(self._pr_drag["last_start"])) > 1e-6 or eff_pitch != int(self._pr_drag["last_pitch"]):
                    self._pr_drag["last_start"] = new_start
                    prev_pitch = int(self._pr_drag["last_pitch"])
                    self._pr_drag["last_pitch"] = eff_pitch
                    self.run_command(
                        format_command("note.move", phrase.id, idx=idx, beat=new_start, pitch=eff_pitch),
                        ctx=ctx,
                        toast=False,
                    )
                    if eff_pitch != prev_pitch and self.audio is not None:
                        self.audio.audition_note(eff_pitch, velocity=0.8, duration_sec=0.22)

        @nb.on_event("pointer_up")
        def _on_pointer_up(_ctx: Any, _ev: dict[str, Any]) -> None:
            was_drag = bool(self._tr_drag or self._mixer_drag or self._pr_drag or self._score_drag)
            was_fx_drag = bool(self._mixer_drag and self._mixer_drag.get("kind") == "fx_bar")
            ruler_drag = self._tr_ruler_drag
            self._tr_ruler_drag = None
            if ruler_drag is not None:
                if ruler_drag.get("moved"):
                    self._apply_track_loop_to_audio(seek_if_outside=True)
                else:
                    self._tr_selected_marker_beat = None
                    if self.audio is not None:
                        bpm_s = max(20.0, float(self._get_bpm()))
                        target_f = max(0, int(round(float(ruler_drag.get("anchor_beat", 0.0)) * (60.0 / bpm_s) * self.audio.sample_rate)))
                        self.audio.seek(target_f)
                self._render_studio(_ctx)
            self._pr_drag = None
            self._pr_hscroll_drag = False
            self._pr_marquee = None
            self._pr_grid_drag = None
            self._score_drag = None
            self._sc_hscroll_drag = False
            self._sc_vscroll_drag = False
            self._tr_drag = None
            self._tr_marquee = None
            self._tr_hscroll_drag = False
            self._tr_vscroll_drag = False
            self._mixer_drag = None
            self._curve_drag = None
            self._lab_drag = None
            self._lab_vscroll_drag = False
            self._lab_hscroll_drag = False
            if was_fx_drag and self._fx_pending_edits:
                self._fx_dirty_at = 0.0
                if self._meter_thread is None:
                    self.flush_fx_slider_edits(force=True)
            if was_drag and self._live_audio_sync_dirty:
                self._live_audio_sync_at = 0.0
                if self._meter_thread is None:
                    self.flush_live_audio_sync(force=True)

        @nb.on_event("wheel")
        def _on_wheel(ctx: Any, ev: dict[str, Any]) -> None:
            rid = str(ev.get("region_id") or "")
            dx = float(ev.get("dx", 0.0))
            dy = float(ev.get("dy", 0.0))
            if rid == "outliner_scroll":
                self._outliner_scroll_accum += dy
                steps = 0
                while self._outliner_scroll_accum >= 0.45:
                    steps -= 1
                    self._outliner_scroll_accum -= 0.45
                while self._outliner_scroll_accum <= -0.45:
                    steps += 1
                    self._outliner_scroll_accum += 0.45
                if steps != 0:
                    self._outliner_scroll = max(0, self._outliner_scroll + steps)
                return
            if rid == "piano_roll_hscroll":
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_pr_left_beat(self.pr_left_beat + delta_h * 1.5)
                return
            if rid == "track_hscroll":
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_tr_left_beat(self.tr_left_beat + delta_h * 2.0)
                return
            if rid == "track_vscroll":
                self._set_tr_scroll_y(self.tr_scroll_y - dy * 48.0)
                return
            if rid == "curve_canvas":
                self._context_menu = None
                loc = ev.get("local")
                if not isinstance(loc, list) or len(loc) < 2:
                    return
                self._handle_curve_pointer_down(ctx, float(loc[0]), float(loc[1]), btn)
                return

            if rid == "track_timeline":
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    self.tr_px_per_beat = max(TR_ZOOM_MIN, min(TR_ZOOM_MAX, round(self.tr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self._set_tr_left_beat(self.tr_left_beat)
                else:
                    scr = ev.get("screen")
                    on_lane_rail = isinstance(scr, list) and len(scr) >= 1 and float(scr[0]) < (self._tr_rect[0] + TR_LANE_W)
                    if on_lane_rail or mods.get("shift"):
                        self._set_tr_scroll_y(self.tr_scroll_y - dy * 48.0)
                    elif abs(dx) > 1e-6:
                        self._set_tr_left_beat(self.tr_left_beat - dx * 2.0)
                        if abs(dy) > 1e-6 and self._tr_max_scroll_y() > 1e-6:
                            self._set_tr_scroll_y(self.tr_scroll_y - dy * 36.0)
                    else:
                        self._set_tr_left_beat(self.tr_left_beat - dy * 2.0)
                return
            if rid == "phrase_score_canvas":
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    new_z = max(PR_ZOOM_MIN, min(PR_ZOOM_MAX, round(self.pr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)
                else:
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    self._set_pr_left_beat(self.pr_left_beat + delta_h * 1.5)
                return
            if rid == "score_hscroll":
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_sc_left_beat(self.sc_left_beat + delta_h * 1.5)
                return
            if rid == "score_vscroll":
                self._set_sc_scroll_y(self.sc_scroll_y - dy * 48.0)
                return
            if rid == "score_canvas":
                mods = ev.get("modifiers") or {}
                if mods.get("ctrl"):
                    self.sc_px_per_beat = max(SC_ZOOM_MIN, min(SC_ZOOM_MAX, round(self.sc_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                    self._set_sc_left_beat(self.sc_left_beat)
                elif mods.get("shift") or abs(dx) > 1e-6:
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    self._set_sc_left_beat(self.sc_left_beat + delta_h * 1.5)
                elif self._sc_max_scroll_y() > 1e-4:
                    self._set_sc_scroll_y(self.sc_scroll_y - dy * 48.0)
                else:
                    self._set_sc_left_beat(self.sc_left_beat - dy * 1.5)
                return
            if rid == "step_grid":
                mods = ev.get("modifiers") or {}
                phrase = self._active_phrase()
                voice = self._active_voice()
                self._step_wheel_accum += dy
                steps = 0
                while self._step_wheel_accum >= 0.95:
                    steps -= 1
                    self._step_wheel_accum -= 0.95
                while self._step_wheel_accum <= -0.95:
                    steps += 1
                    self._step_wheel_accum += 0.95
                if steps != 0:
                    eff_mode = self._resolve_step_lane_mode(phrase, voice)
                    if mods.get("shift") and eff_mode == "scale":
                        self.step_scale_octave = max(2, min(6, self.step_scale_octave - steps))
                    else:
                        max_bars = max(1, int(math.ceil(float(phrase.payload.get("length_bars", 4.0))))) if phrase else 4
                        self.step_bar_idx = max(0, min(max_bars - 1, self.step_bar_idx + steps))
                return

            if rid == "lab_fx_rack":
                self._lab_fx_scroll_accum += dy
                steps = 0
                while self._lab_fx_scroll_accum >= 0.45:
                    steps -= 1
                    self._lab_fx_scroll_accum -= 0.45
                while self._lab_fx_scroll_accum <= -0.45:
                    steps += 1
                    self._lab_fx_scroll_accum += 0.45
                if steps:
                    self._lab_fx_scroll = max(0, self._lab_fx_scroll + steps)
                    self._render_studio(ctx)
                return

            if rid == "lab_palette":
                self._lab_pal_scroll_accum += dy
                steps = 0
                while self._lab_pal_scroll_accum >= 0.45:
                    steps -= 1
                    self._lab_pal_scroll_accum -= 0.45
                while self._lab_pal_scroll_accum <= -0.45:
                    steps += 1
                    self._lab_pal_scroll_accum += 0.45
                if steps != 0:
                    self._lab_pal_scroll = max(0, self._lab_pal_scroll + steps)
                    self._render_studio(ctx)
                return

            if rid == "lab_hscroll":
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                bout = self._lab_board_out
                max_l = max(0.0, (bout.total_beats - bout.grid_w / max(10.0, bout.px_per_beat))) if bout else 64.0
                self._lab_left_beat = max(0.0, min(max_l, round(self._lab_left_beat + delta_h * 2.0, 2)))
                self._render_studio(ctx)
                return

            if rid in ("lab_board", "lab_key_rail", "lab_vscroll"):
                mods = ev.get("modifiers") or {}
                if rid == "lab_board" and mods.get("ctrl"):
                    self._lab_px_per_beat = max(14.0, min(96.0, round(self._lab_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                elif rid == "lab_board" and (abs(dx) > 1e-6 or mods.get("shift") or mods.get("alt")):
                    delta_h = -dx if abs(dx) > 1e-6 else -dy
                    bout = self._lab_board_out
                    max_l = max(0.0, (bout.total_beats - bout.grid_w / max(10.0, bout.px_per_beat)) + 4.0) if bout else 64.0
                    self._lab_left_beat = max(0.0, min(max_l, round(self._lab_left_beat + delta_h * 2.0, 2)))
                else:
                    self._lab_wheel_accum += dy
                    steps = 0
                    while self._lab_wheel_accum >= 0.45:
                        steps += 1
                        self._lab_wheel_accum -= 0.45
                    while self._lab_wheel_accum <= -0.45:
                        steps -= 1
                        self._lab_wheel_accum += 0.45
                    if steps != 0:
                        min_top = LAB_MIN_PITCH + LAB_VISIBLE_PITCH_ROWS - 1
                        self._lab_top_pitch = max(min_top, min(LAB_MAX_PITCH, self._lab_top_pitch + steps))
                self._render_studio(ctx)
                return

            if rid == "pr_grid_badge":
                self._context_menu = None
                self._pr_grid_sel = None
                self._render_studio(ctx)
                return

            if rid == "pr_grid_ruler":
                self._context_menu = None
                phrase = self._active_phrase()
                loc = ev.get("local")
                if phrase is None or not isinstance(loc, list) or len(loc) < 1:
                    return
                lx_r = float(loc[0])
                total_b = self._pr_total_beats()
                raw_b = max(0.0, min(total_b, self.pr_left_beat + lx_r / max(12.0, self.pr_px_per_beat)))
                beat_i = min(max(0.0, math.floor(raw_b)), max(0.0, total_b - 1.0))
                rg = normalize_rhythm_grid(phrase.metadata.get("rhythm_grid"))

                # Right-click a beat on the Grid Ruler cycles `÷3 -> ÷5 -> Sw66 -> Clear` in 1 click!
                if btn == "right":
                    cur_sp = next((sp for sp in rg["spans"] if sp["start"] <= raw_b + 1e-3 and raw_b < sp["end"] + 1e-3), None)
                    if cur_sp is None:
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{beat_i:g}:{beat_i + 1.0:g}", div=3), ctx=ctx, toast=False)
                    elif int(cur_sp["div"]) == 3 and not cur_sp.get("ratios"):
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{cur_sp['start']:g}:{cur_sp['end']:g}", div=5), ctx=ctx, toast=False)
                    elif int(cur_sp["div"]) == 5 and not cur_sp.get("ratios"):
                        self.run_command(format_command("phrase.set_grid", phrase.id, span=f"{cur_sp['start']:g}:{cur_sp['end']:g}", div=2, ratios="2,1"), ctx=ctx, toast=False)
                    else:
                        self.run_command(format_command("phrase.set_grid", phrase.id, clear_span=f"{cur_sp['start']:g}:{cur_sp['end']:g}"), ctx=ctx, toast=False)
                    return

                if btn != "left":
                    return

                # Check if user grabbed the internal divider handle of an existing 2-way weighted/swing span
                for sp in rg["spans"]:
                    if int(sp["div"]) == 2 and sp.get("ratios") and len(sp["ratios"]) == 2:
                        r0, r1 = float(sp["ratios"][0]), float(sp["ratios"][1])
                        split_b = float(sp["start"]) + (float(sp["end"]) - float(sp["start"])) * (r0 / max(1e-6, r0 + r1))
                        div_lx = (split_b - self.pr_left_beat) * self.pr_px_per_beat
                        if abs(lx_r - div_lx) <= 8.0:
                            self._pr_grid_sel = (float(sp["start"]), float(sp["end"]))
                            self._pr_grid_drag = {
                                "kind": "swing_div",
                                "start": float(sp["start"]),
                                "end": float(sp["end"]),
                                "last_pct": int(round(100.0 * r0 / max(1e-6, r0 + r1))),
                            }
                            return

                # Otherwise start selecting a beat/span range `[s0, s1)` on the Grid Ruler!
                self._pr_grid_sel = (beat_i, min(total_b, beat_i + 1.0))
                self._pr_grid_drag = {"kind": "span_sel", "anchor": beat_i}
                self._render_studio(ctx)
                return

            if rid != "piano_roll":
                return
            mods = ev.get("modifiers") or {}
            if mods.get("ctrl"):
                new_z = max(PR_ZOOM_MIN, min(PR_ZOOM_MAX, round(self.pr_px_per_beat * (1.12 if dy > 0 else 0.89), 1)))
                self.run_command(format_command("view.zoom", new_z), ctx=ctx, toast=False)
                return
            if abs(dx) > 1e-6 or mods.get("shift") or mods.get("alt"):
                delta_h = -dx if abs(dx) > 1e-6 else -dy
                self._set_pr_left_beat(self.pr_left_beat + delta_h * 1.5)
                return
            # Fractional wheel accumulator (`SPEC-015` §4.4 — smooth 1-row steps!)
            self._pr_scroll_accum += dy
            steps = 0
            while self._pr_scroll_accum >= PR_WHEEL_THRESHOLD:
                steps += 1
                self._pr_scroll_accum -= PR_WHEEL_THRESHOLD
            while self._pr_scroll_accum <= -PR_WHEEL_THRESHOLD:
                steps -= 1
                self._pr_scroll_accum += PR_WHEEL_THRESHOLD
            if steps != 0:
                min_top = MIN_PITCH + VISIBLE_PITCH_ROWS - 1
                self.pr_top_pitch = max(min_top, min(MAX_PITCH, self.pr_top_pitch + steps))

        @nb.on_event("key")
        def _on_key(ctx: Any, ev: dict[str, Any]) -> None:
            key = str(ev.get("key", ""))
            mods = ev.get("modifiers") or {}
            ctrl = bool(mods.get("ctrl") or mods.get("meta"))
            shift = bool(mods.get("shift"))

            if key == "Escape":
                if self._context_menu is not None:
                    self._context_menu = None
                elif self.view_mode == "lab" and self._lab_tool == "cut":
                    self._lab_tool = "select"
                    self._lab_cut_hover_beat = None
                    self._lab_cut_hover_block_id = None
                    self._render_studio(ctx)
                elif self.show_compose:
                    self.show_compose = False
                elif self.show_voice_designer:
                    self.show_voice_designer = False
                elif self.show_song_info:
                    self._flush_song_info_drafts(ctx=ctx, toast=False)
                    self.show_song_info = False
                elif self.show_help:
                    self.show_help = False
                elif self.show_transcript:
                    self.show_transcript = False
                elif self.view_mode == "editor":
                    self.run_command("view.canvas", ctx=ctx, toast=False)
                return

            if self.view_mode == "lab" and not ctrl and not bool(mods.get("alt")) and key.lower() == "c":
                self._lab_tool = "select" if self._lab_tool == "cut" else "cut"
                self._lab_cut_hover_beat = None
                self._lab_cut_hover_block_id = None
                self._render_studio(ctx)
                return

            if key == "F9":
                self.toggle_video_recording(ctx=ctx)
                return

            if key in ("F1", "?"):
                self._context_menu = None
                self.show_compose = False
                self.show_help = not self.show_help
                return

            if ctrl and key.lower() == "b":
                self.run_command("view.toggle_outliner", ctx=ctx, toast=False)
                return
            if ctrl and key.lower() == "z":
                self.run_command("history.redo" if shift else "history.undo", ctx=ctx)
                return
            if ctrl and key.lower() == "y":
                self.run_command("history.redo", ctx=ctx)
                return

            if key == "Enter" and self.view_mode == "canvas" and self.focal_node_id:
                self.run_command(format_command("view.focus", self.focal_node_id, open_editor=True), ctx=ctx, toast=False)
                return

            if key == "Space":
                focal = self._focal_node()
                if focal is not None and focal.kind in ("track", "mix_board", "mix_channel", "fx_chain"):
                    mode = "track"
                elif focal is not None and focal.kind == "score":
                    mode = "score"
                elif focal is not None and focal.kind == "realization":
                    mode = "realization"
                else:
                    mode = "melody"
                self.toggle_playback(mode=mode, force_stop_any=True)
                return

            if ctrl and key.lower() == "a" and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase":
                    self.selected_note_indices = set(range(len(focal.payload.get("notes") or [])))
                elif focal is not None and focal.kind == "track":
                    self._tr_selected_clip_ids = {str(cl["clip_id"]) for cl in (focal.payload.get("clips") or ())}
                    self._tr_selected_auto_ids = {str(au["auto_id"]) for au in (focal.payload.get("automations") or ())}
                return

            if ctrl and key.lower() == "c" and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase" and self.selected_note_indices:
                    notes = focal.payload.get("notes") or []
                    sel = [dict(notes[i]) for i in sorted(self.selected_note_indices) if 0 <= i < len(notes)]
                    if sel:
                        min_b = min(float(n.get("start_beat", 0.0)) for n in sel)
                        self._note_clipboard = [
                            {
                                "start_beat": float(n.get("start_beat", 0.0)) - min_b,
                                "dur_beats": _note_dur(n),
                                "pitch": int(n.get("pitch", 60)),
                                "velocity": int(n.get("velocity", 96)),
                            }
                            for n in sel
                        ]
                        ctx.toast(f"Copied {len(sel)} note(s)")
                elif focal is not None and focal.kind == "track":
                    self._track_copy_selected(ctx)
                return

            if ctrl and key.lower() == "v" and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase" and focal.is_editable and self._note_clipboard:
                    notes = focal.payload.get("notes") or []
                    if self.selected_note_indices:
                        sel_notes = [notes[i] for i in self.selected_note_indices if 0 <= i < len(notes)]
                        offset_b = max((float(n.get("start_beat", 0.0)) + _note_dur(n) for n in sel_notes), default=0.0)
                    else:
                        offset_b = max((float(n.get("start_beat", 0.0)) + _note_dur(n) for n in notes), default=0.0)
                    res = self.run_command(
                        format_command("note.paste", focal.id, notes_json=json.dumps(self._note_clipboard), offset_beat=offset_b),
                        ctx=ctx,
                    )
                    if res.ok and res.data.get("indices"):
                        self.selected_note_indices = set(int(i) for i in res.data["indices"])
                elif focal is not None and focal.kind == "track" and focal.is_editable:
                    self._track_paste_clipboard(ctx)
                return

            if ctrl and key.lower() == "d" and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase" and focal.is_editable and self.selected_note_indices:
                    notes = focal.payload.get("notes") or []
                    sel = [dict(notes[i]) for i in sorted(self.selected_note_indices) if 0 <= i < len(notes)]
                    if sel:
                        min_b = min(float(n.get("start_beat", 0.0)) for n in sel)
                        max_e = max(float(n.get("start_beat", 0.0)) + _note_dur(n) for n in sel)
                        rel = [
                            {
                                "start_beat": float(n.get("start_beat", 0.0)) - min_b,
                                "dur_beats": _note_dur(n),
                                "pitch": int(n.get("pitch", 60)),
                                "velocity": int(n.get("velocity", 96)),
                            }
                            for n in sel
                        ]
                        res = self.run_command(
                            format_command("note.paste", focal.id, notes_json=json.dumps(rel), offset_beat=max_e),
                            ctx=ctx,
                        )
                        if res.ok and res.data.get("indices"):
                            self.selected_note_indices = set(int(i) for i in res.data["indices"])
                elif focal is not None and focal.kind == "track" and focal.is_editable:
                    self._track_duplicate_selected(ctx)
                return

            if key in ("ArrowUp", "ArrowDown") and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase" and focal.is_editable:
                    alt = bool(mods.get("alt"))
                    if shift or alt:
                        semi = (12 if shift else 1) * (1 if key == "ArrowUp" else -1)
                        self._transpose_active_phrase_notes(ctx, semi)
                        return

            if key in ("Delete", "Backspace") and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase" and focal.is_editable and self.selected_note_indices:
                    notes = focal.payload.get("notes") or []
                    valid = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
                    self.selected_note_indices.clear()
                    if len(valid) == 1:
                        self.run_command(format_command("note.delete", focal.id, idx=valid[0]), ctx=ctx)
                    elif len(valid) > 1:
                        self.run_command(
                            format_command("note.delete_many", focal.id, indices=",".join(str(i) for i in valid)),
                            ctx=ctx,
                        )
                elif focal is not None and focal.kind == "track" and focal.is_editable:
                    cids = sorted(self._tr_selected_clip_ids)
                    aids = sorted(self._tr_selected_auto_ids)
                    self._tr_selected_clip_ids.clear()
                    self._tr_selected_auto_ids.clear()
                    if len(cids) + len(aids) > 1:
                        self.run_command(
                            format_command(
                                "track.delete_many",
                                focal.id,
                                clips=",".join(cids) if cids else None,
                                autos=",".join(aids) if aids else None,
                            ),
                            ctx=ctx,
                        )
                    elif len(cids) == 1:
                        self.run_command(format_command("track.delete_clip", focal.id, clip_id=cids[0]), ctx=ctx)
                    elif len(aids) == 1:
                        self.run_command(format_command("track.delete_auto", focal.id, auto_id=aids[0]), ctx=ctx)

        @nb.render
        def _render(ctx: Any) -> Any:
            return self._render_studio(ctx)

    # --- Layout & Text Metrics Helpers (Gesso SPEC-021 native modal layers & text metrics) ---

    def _help_card_rect(self, vw: float) -> tuple[float, float, float, float]:
        hw, hh = 416.0, 296.0
        return (max(12.0, vw - hw - 12.0), 50.0, hw, hh)

    def _trunc(
        self,
        text: str,
        max_width: float,
        font_size: float = 11.0,
        *,
        mono: bool = False,
        bold: bool = False,
    ) -> str:
        return str(self.gesso.truncate_text(text, max_width, font_size, mono=mono, bold=bold))

    # --- Rendering (Topbar + Canvas Home / Focused Editor + Command Bar + NodeContextMenu) ---

    def _render_studio(self, ctx: Any) -> Any:
        with self.controller._lock:
            return self._render_studio_unlocked(ctx)

    def _render_studio_unlocked(self, ctx: Any) -> Any:
        self._ensure_selections()
        pol = self._policy_for_view(self.view_mode)
        if int(pol.idle_fps) != self._last_policy_idle:
            self._last_policy_idle = int(pol.idle_fps)
            self.notebook.shell_policy = pol
            try:
                ctx.set_shell_policy(pol)
            except Exception:
                pass
        vw, vh = self._logical_viewport(ctx)
        nb = self.notebook
        nb.clear_widgets()
        sc = ctx.screen
        C = self.gesso.Color
        if self.render_busy:
            ctx.patch_overlay("live_render", self._build_render_overlay())

        # 1. Persistent Topbar
        sc.rounded_rect(
            6, 4, vw - 12, 42, corner_radius=8,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1F2937),
        )
        sc.text(16, 15, "SUPER STUDIO", font_size=13.5, bold=True, color=C.from_hex(0x38BDF8))
        status_col = 0x38BDF8 if self.status_message == "Synced" else (0xF87171 if self.status_message == "Error" else 0x94A3B8)
        sc.text(130, 17, self._trunc(self.status_message, 48.0, 10.0, mono=True), font_size=10.0, mono=True, color=C.from_hex(status_col))

        dag_btn_rect = (182.0, 11.0, 58.0, 28.0)
        nb.button(
            "btn_toggle_outliner",
            "☰ DAG",
            accent=C.from_hex(0x0284C7 if self.show_outliner else 0x475569),
            rect=dag_btn_rect,
        )

        focal = self._focal_node()
        ed_kind_lbl = {
            "phrase": "♪ Phrase",
            "score": "♬ Score",
            "voice": "◈ Voice",
            "realization": "◉ Take",
            "decimal": "ƒ Value",
            "text": "¶ Text",
            "track": "▤ Track",
            "mix_board": "⊞ Mixer",
        }.get(focal.kind if focal else "", "♪ Editor")
        mode_rect = (246.0, 9.0, 192.0, 32.0)
        nb.segmented_tabs(
            "mode_tabs",
            [("editor", ed_kind_lbl), ("lab", "ƒ Lab"), ("canvas", "☍ Graph")],
            value=self.view_mode,
            rect=mode_rect,
        )

        # #bpm chip (right-clickable -> NodeContextMenu! Shows ƒ badge if derived!)
        bpm_node = self._bpm_node()
        bpm_derived = bpm_node is not None and bpm_node.is_derived
        bpm_box = (442.0, 9.0, 126.0, 32.0)
        sc.rounded_rect(
            *bpm_box, corner_radius=5,
            fill=C.from_hex(0x1E1B12 if bpm_derived else 0x0F172A),
            border_width=1.1,
            border_color=C.from_hex(0xF59E0B if bpm_derived else 0x334155),
        )
        sc.text(
            450, 18,
            "ƒ#bpm" if bpm_derived else "#bpm",
            font_size=10.5, mono=True, bold=bpm_derived,
            color=C.from_hex(0xFBBF24 if bpm_derived else 0x94A3B8),
        )
        bpm_input_rect = (500.0, 11.0, 62.0, 28.0)
        nb.text_input(
            "bpm_input",
            "",
            value=f"{self._get_bpm():.0f}",
            placeholder="120",
            rect=bpm_input_rect,
        )
        if bpm_node is not None:
            sc.hit_region(f"node:{bpm_node.id}", *bpm_box, capture_drag=False, cursor="pointer")

        # #key chip: 1-click key dropdown + right-clickable badge -> NodeContextMenu (`BUG-044`)
        key_node = self._key_node()
        key_derived = key_node is not None and key_node.is_derived
        key_box = (576.0, 9.0, 136.0, 32.0)
        sc.rounded_rect(
            *key_box, corner_radius=5,
            fill=C.from_hex(0x131B2E if key_derived else 0x0F172A),
            border_width=1.1,
            border_color=C.from_hex(0x818CF8 if key_derived else 0x334155),
        )
        prefix_k = "ƒ#" if key_derived else "#key"
        sc.text(
            581, 18,
            prefix_k,
            font_size=10.0, mono=True, bold=key_derived,
            color=C.from_hex(0xC7D2FE if key_derived else 0x94A3B8),
        )
        cur_k = self._get_key()
        top_key_opts = [(k, lbl) for k, lbl in SCORE_KEY_OPTIONS if k]
        if cur_k and not any(k == cur_k for k, _ in top_key_opts):
            top_key_opts.insert(0, (cur_k, cur_k[:9]))
        nb.dropdown("top_key_sel", "", top_key_opts, value=cur_k or "C major", rect=(612.0, 11.0, 96.0, 28.0))
        if key_node is not None:
            sc.hit_region(f"node:{key_node.id}", 576.0, 9.0, 36.0, 32.0, capture_drag=False, cursor="pointer")

        play_rect = (720.0, 11.0, 86.0, 28.0)
        nb.button(
            "btn_play",
            "⏳ Loading" if self._play_loading else ("■ Stop" if self.is_playing else "▶ Play"),
            accent=C.from_hex(0xF59E0B if self._play_loading else (0xEF4444 if self.is_playing else 0x22C55E)),
            rect=play_rect,
        )

        # Built-in YouTube 1080p + 48kHz Audio Recorder button (`SPEC-038` / `F9`)
        if self.recorder.is_recording:
            el_s = int(self.recorder.elapsed_sec)
            rec_lbl = f"■ {el_s // 60:02d}:{el_s % 60:02d}"
            rec_acc = 0xEF4444
        elif self.recorder.is_exporting:
            rec_lbl = f"⏳ {int(round(self.recorder.export_progress * 100)):d}%"
            rec_acc = 0xD97706
        else:
            rec_lbl = "● Rec"
            rec_acc = 0x991B1B
        nb.button("btn_rec_video", rec_lbl, accent=C.from_hex(rec_acc), rect=(812.0, 11.0, 74.0, 28.0))

        song_title_val = self._get_song_title()
        song_notes_val = self._get_song_notes()
        has_song_meta = bool(song_title_val or song_notes_val)
        song_w = max(76.0, min(156.0, (vw - 216.0) - 892.0))
        song_x = vw - 216.0 - song_w
        song_lbl = self._trunc(
            f"¶ {song_title_val}" if song_title_val else "¶ Song Notes",
            song_w - 14.0,
            10.5,
        )
        song_acc = 0x0284C7 if self.show_song_info else (0x1E3A5F if has_song_meta else 0x334155)
        nb.button("btn_toggle_song_info", song_lbl, accent=C.from_hex(song_acc), rect=(song_x, 11.0, song_w, 28.0))

        help_rect = (vw - 210.0, 11.0, 28.0, 28.0)
        undo_rect = (vw - 176.0, 11.0, 78.0, 28.0)
        redo_rect = (vw - 92.0, 11.0, 78.0, 28.0)
        nb.button("btn_toggle_help", "?", accent=C.from_hex(0x0284C7 if self.show_help else 0x334155), rect=help_rect)
        nb.button("btn_undo", "↶ Undo", accent=C.from_hex(0x64748B), rect=undo_rect)
        nb.button("btn_redo", "↷ Redo", accent=C.from_hex(0x64748B), rect=redo_rect)

        ws = None
        if self.view_mode == "canvas":
            ws = self._render_canvas_home(ctx, vw, vh)
        elif self.view_mode == "lab":
            ctx.patch_overlay("canvas_selection", [], space="world")
            self._render_phrase_lab(ctx, vw, vh)
        else:
            ctx.patch_overlay("canvas_selection", [], space="world")
            self._render_focused_editor(ctx, vw, vh)

        # 2. Persistent Bottom Command Bar + Optional Transcript Drawer (`SPEC-015` §4.3)
        self._render_command_bar(ctx, vw, vh)

        # 3 & 4. Floating Modal Popovers via Gesso native `z_layer=10` / `layer=10` (`SPEC-021`)
        if self._context_menu is not None:
            self._render_context_menu(ctx, vw, vh)
        elif self.show_voice_designer:
            self._render_voice_designer_modal(ctx, vw, vh)
        elif self.show_compose:
            self._render_compose_modal(ctx, vw, vh)
        elif self.show_song_info:
            self._render_song_info_modal(ctx, vw, vh)
        elif self.show_help:
            self._render_help_card(ctx, vw, vh)
        else:
            ctx.patch_overlay("modal_popover", [], z_layer=10)

        # While video recording is active, track cursor hover across panels & cache widget centers (`BUG-048`)
        if self.recorder.is_recording:
            for hr in sc.hit_regions:
                hr.hover_events = True
            if self.view_mode != "canvas":
                sc.hit_region(
                    "rec_cursor_bg",
                    0.0,
                    0.0,
                    vw,
                    vh,
                    capture_drag=False,
                    hover_events=True,
                    cursor="default",
                    layer=-100,
                )
            centers: dict[str, tuple[float, float]] = {}
            for w in getattr(nb, "_widgets", ()):
                r = getattr(w, "rect", None)
                if r is not None and len(r) == 4:
                    centers[str(w.id)] = (float(r[0]) + float(r[2]) * 0.5, float(r[1]) + float(r[3]) * 0.5)
            self._rec_widget_centers = centers

        return ws

    def _context_help_content(self) -> tuple[str, list[tuple[str, str]], str]:
        """Return compact `(title, [(shortcut, description), ...], cmd_examples)` for the active context."""
        if self.view_mode == "lab":
            return (
                "ƒ Lab — Focused Piano-Roll Motif Board",
                [
                    ("Left Palette '+'", "Drop any phrase onto the Motif Piano Roll"),
                    ("Drag Horizontal", "Move motif block in time (snapped to grid)"),
                    ("Drag Vertical", "Transpose block (Chromatic default; Dia / Shift = In Key)"),
                    ("Drag Left/Right Edge", "Non-destructively slice / trim a motif block"),
                    ("Alt+Drag / Dup", "Stamp a linked duplicate block onto the board"),
                    ("Dbl-Click block", "Open source phrase in Piano Roll / Score Editor"),
                ],
                "view.lab · phrase.arrange · lab.add_block · lab.split_block",
            )
        if self.view_mode == "canvas":
            return (
                "Lineage Graph (DAG)",
                [
                    ("Drag / Wheel", "Pan canvas · zoom to cursor"),
                    ("Click / Dbl-Click", "Select node · open Kind Editor"),
                    ("Right-Click card", "Node menu (Derive, Thaw, Name, Use)"),
                    ("Full Graph", "Toggle local lineage vs entire project"),
                    ("Ctrl+B / Esc", "Toggle Outliner · return to Editor"),
                    ("Ctrl+Z / Ctrl+Y", "Undo / Redo any DAG change"),
                ],
                "view.lineage · focus phrase_piano · node.thaw <id>",
            )
        focal = self._focal_node()
        kind = focal.kind if focal is not None else "phrase"
        if kind == "phrase":
            return (
                "Piano Roll & Lyrics",
                [
                    ("Click / Drag", "Add note · move · edge drag resize"),
                    ("Right-Click", "Delete note · empty = Phrase menu"),
                    ("Shift+Click/Drag", "Toggle select · marquee box select"),
                    ("Ctrl+A/C/V/D", "Select all · copy · paste · duplicate"),
                    ("Shift/Alt + ↑/↓", "Transpose ±12st / ±1st"),
                    ("Wheel/Shift/Ctrl", "Pitch (0..127) · pan beats · zoom"),
                    ("Space / Del", "Play melody · delete selected notes"),
                    ("Right-Click Text", "Lyrics DAG menu · Ctrl+B Outliner"),
                ],
                "bpm 128 · phrase.chords \"Am | F | C | G\" · phrase.merge",
            )
        if kind == "voice":
            return (
                "Voice & Instrument",
                [
                    ("Engine → Model", "Engine auto-forces Vocal/Inst role"),
                    ("◉ Designer", "Synthesize / sculpt / morph new SVS voices"),
                    ("Drop WAV / FLAC", "Zero-shot singer / timbre ref audio"),
                    ("⚡ Guide / ✦ Render", "Test vs chambered Phrase + Seed"),
                    ("Right-Click Text", "Open DAG menu on caption node"),
                    ("Revolver Bar", "Click ♪ Phrase / ◈ Voice / ◉ Take"),
                ],
                "voice.design voice_vocal mode=synth formant=-2.5 grit=0.3",
            )
        if kind == "score":
            return (
                "Multi-Stave Partituuri (Score)",
                [
                    ("+ Staff / Phrase", "Stack editable or ƒ derived staves"),
                    ("Shared Phrase", "Route 1 phrase to 2+ voices at once"),
                    ("Click / Drag Note", "Edit canonical notes on 5-line staves"),
                    ("Right-Click Note", "Delete note · Rail right-click: Menu"),
                    ("M / S / ↑ / ↓", "Mute/Solo & reorder staves live"),
                    ("Space / ▶ Score", "Live polyphonic multi-voice preview"),
                    ("✦ → Track", "1-click render staves into Track"),
                ],
                "score.create · score.add_staff · score.to_track",
            )
        if kind == "track":
            return (
                "Track Arrangement",
                [
                    ("Click Lane", "Select lane for + Clip / + Fade"),
                    ("+ Clip / Drag", "Place take · drag beats or lanes"),
                    ("Ctrl+D / Delete", "Duplicate clip · delete clip/auto"),
                    ("Right-Click Clip", "DAG menu on source take or curve"),
                    ("Wheel / Ctrl", "Scroll beats · zoom timeline"),
                    ("Space / ✦ Render", "Live track + auto · bounce full mix"),
                ],
                "track.add_clip track_song <take> · track.set_bars",
            )
        if kind in ("mix_board", "mix_channel", "fx_chain"):
            return (
                "Mixer Console & FX Rack",
                [
                    ("Drag Fader/Pan", "Live <10ms gain (-48..+6dB) & pan"),
                    ("Dbl-Click", "Reset fader to 0dB · pan to Ctr"),
                    ("Click Strip", "Inspect Name, Key, Sends & FX Rack"),
                    ("Master Strip", "Edit Target LUFS & Master Bus FX"),
                    ("FX < > ON × SC", "Reorder · bypass · knobs · sidechain"),
                    ("Right-Click dB", "DAG menu on gain, pan, send or FX"),
                    ("⬇ Export WAV", "Export 48kHz stereo master WAV"),
                ],
                "mixer.set_gain ch_piano -3 · export.master",
            )
        return (
            "Node & Value Editor",
            [
                ("Click Revolver", "Rotate Phrase / Voice / Take / Track / Mixer"),
                ("Right-Click Node", "Derive & Replace · Thaw · Rename · ⇄ Use"),
                ("DAG Outliner", "Click to focus · Wheel scroll · Ctrl+B toggle"),
                ("Command Bar (>)", "Type any command + Enter · Log shows .ss"),
                ("Ctrl+Z / Ctrl+Y", "Undo / Redo across the entire DAG"),
            ],
            "bpm 120 · decimal.derive bpm op=scale factor=0.5 replace_id=bpm",
        )

    def _resolve_optional_tag(self, tag: str) -> Node | None:
        try:
            return self.controller.graph.resolve_tag(tag)
        except KeyError:
            return None

    def _get_song_title(self) -> str:
        n = self._resolve_optional_tag("project.title")
        return n.as_text().strip() if (n is not None and n.kind == "text") else ""

    def _get_song_notes(self) -> str:
        n = self._resolve_optional_tag("project.notes")
        return n.as_text() if (n is not None and n.kind == "text") else ""

    def _load_song_info_drafts(self) -> None:
        self._song_title_draft = self._get_song_title()
        self._song_notes_draft = self._get_song_notes()

    def _flush_song_info_drafts(self, *, ctx: Any = None, toast: bool = False) -> None:
        cur_t = self._get_song_title()
        cur_n = self._get_song_notes()
        new_t = self._song_title_draft.strip()
        new_n = self._song_notes_draft
        if new_t != cur_t:
            self.run_command(format_command("project.set_title", new_t), ctx=ctx, toast=toast)
        if new_n != cur_n:
            self.run_command(format_command("project.set_notes", new_n), ctx=ctx, toast=(toast and new_t == cur_t))

    def _render_song_info_modal(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color
        mw = min(560.0, vw - 48.0)
        mh = min(400.0, vh - 96.0)
        mx = max(24.0, (vw - mw) * 0.5)
        my = max(58.0, (vh - mh) * 0.42)

        sc.hit_region("song_info_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)
        ov.rounded_rect(0.0, 0.0, vw, vh, fill=C(4, 8, 18, 155))
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=10.0,
            fill=C(11, 17, 32, 252), border_width=1.5, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "¶  Song Title & Memories",
            font_size=13.0, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_song_info",
            "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 26.0, 24.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 36.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        ov.text(mx + 16.0, my + 46.0, "Song Title (#project.title)", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.text_input(
            "song_title_in",
            "",
            value=self._song_title_draft,
            placeholder="Name this song...",
            rect=(mx + 16.0, my + 64.0, mw - 32.0, 30.0),
            layer=10,
        )

        ov.text(mx + 16.0, my + 104.0, "Memories, Story & Liner Notes (#project.notes)", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        notes_h = max(120.0, mh - 188.0)
        nb.text_area(
            "song_notes_in",
            "",
            value=self._song_notes_draft,
            placeholder="Write memories, stories, recording notes, or thoughts about this song...",
            rect=(mx + 16.0, my + 122.0, mw - 32.0, notes_h),
            layer=10,
        )

        t_node = self._resolve_optional_tag("project.title")
        n_node = self._resolve_optional_tag("project.notes")
        prov_s = (
            f"DAG: title={t_node.id if t_node else 'new'} · notes={n_node.id if n_node else 'new'}"
        )
        fy = my + mh - 42.0
        ov.text(mx + 16.0, fy + 8.0, prov_s, font_size=9.2, mono=True, color=C.from_hex(0x64748B))
        nb.button(
            "btn_song_notes_open_dag",
            "¶ Open in DAG",
            accent=C.from_hex(0x334155),
            rect=(mx + mw - 224.0, fy, 102.0, 28.0),
            layer=10,
        )
        nb.button(
            "btn_song_info_save",
            "Save & Close",
            accent=C.from_hex(0x16A34A),
            rect=(mx + mw - 116.0, fy, 100.0, 28.0),
            layer=10,
        )
        ctx.patch_overlay("modal_popover", ov.commands, z_layer=10)

    def _render_help_card(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color
        hx, hy, hw, hh = self._help_card_rect(vw)
        title, rows, cmds = self._context_help_content()

        # Modal layer=10 backdrop automatically occludes all lower-layer widgets & hit regions (`SPEC-021`)
        sc.hit_region("help_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        ov.rounded_rect(
            hx, hy, hw, hh, corner_radius=8,
            fill=C(11, 17, 32, 250), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            hx + 12.0, hy + 9.0,
            self._trunc(f"?  {title}", hw - 52.0, 12.0, bold=True),
            font_size=12.0, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_help",
            "×",
            accent=C.from_hex(0x475569),
            rect=(hx + hw - 32.0, hy + 6.0, 24.0, 22.0),
            layer=10,
        )
        ov.rounded_rect(hx + 8.0, hy + 33.0, hw - 16.0, 1.0, fill=C.from_hex(0x1E293B))

        ry = hy + 42.0
        for key_lbl, desc in rows[:8]:
            ov.text(
                hx + 12.0, ry,
                self._trunc(key_lbl, 128.0, 10.0, mono=True, bold=True),
                font_size=10.0, mono=True, bold=True, color=C.from_hex(0x7DD3FC),
            )
            ov.text(
                hx + 148.0, ry,
                self._trunc(desc, hw - 160.0, 10.0),
                font_size=10.0, color=C.from_hex(0xE2E8F0),
            )
            ry += 24.0

        # Compact CLI examples footer
        fy = hy + hh - 46.0
        ov.rounded_rect(hx + 8.0, fy - 4.0, hw - 16.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(hx + 12.0, fy + 2.0, "Command Bar (>):", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))
        ov.text(
            hx + 12.0, fy + 18.0,
            self._trunc(cmds, hw - 24.0, 9.5, mono=True),
            font_size=9.5, mono=True, color=C.from_hex(0xFBBF24),
        )
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    def _render_compose_modal(self, ctx: Any, vw: float, vh: float) -> None:
        """Compact Composable Procedural Phrase Modal on Gesso native `z_layer=10` (`SPEC-020` / `WRK-016`)."""
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        cx, _cw = self._content_bounds(vw)
        mw, mh = 516.0, 360.0
        mx = max(12.0, min(vw - mw - 12.0, cx + 64.0))
        my = max(54.0, min(vh - mh - 46.0, 122.0))

        # Modal layer=10 backdrop automatically occludes all lower-layer widgets & hit regions
        sc.hit_region("compose_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=9,
            fill=C(11, 17, 32, 252), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "ƒ Procedural Phrase Composer (Composable DAG)",
            font_size=12.5, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button(
            "btn_close_compose", "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 24.0, 22.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 35.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # --- Section 1: Create Source Phrase ---
        ov.text(mx + 14.0, my + 42.0, "1. CREATE SOURCE PHRASE (live DAG inputs)", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))

        # Chords row
        ov.text(mx + 14.0, my + 65.0, "Chords", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.text_input(
            "compose_chords_in", "",
            value=self._comp_chords,
            placeholder="Am | F | C | G  or  i | VI | III | VII",
            rect=(mx + 64.0, my + 58.0, 224.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_voicing_sel", "",
            [("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
            value=self._comp_voicing,
            rect=(mx + 294.0, my + 58.0, 108.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_gen_chords", "✦ Chords",
            accent=C.from_hex(0x38BDF8),
            rect=(mx + 408.0, my + 58.0, 94.0, 26.0),
            layer=10,
        )

        # Euclidean row
        ov.text(mx + 14.0, my + 98.0, "Euclid", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        ov.text(mx + 66.0, my + 98.0, "k", font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))
        nb.text_input("compose_euc_k", "", value=self._comp_euc_k, placeholder="5", rect=(mx + 78.0, my + 91.0, 42.0, 26.0), layer=10)
        ov.text(mx + 128.0, my + 98.0, "n", font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))
        nb.text_input("compose_euc_n", "", value=self._comp_euc_n, placeholder="8", rect=(mx + 140.0, my + 91.0, 42.0, 26.0), layer=10)
        ov.text(mx + 190.0, my + 98.0, "rot", font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC))
        nb.text_input("compose_euc_rot", "", value=self._comp_euc_rot, placeholder="0", rect=(mx + 216.0, my + 91.0, 42.0, 26.0), layer=10)
        nb.dropdown(
            "compose_euc_step", "",
            [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4")],
            value=self._comp_euc_step,
            rect=(mx + 266.0, my + 91.0, 136.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_gen_euclid", "✦ Rhythm",
            accent=C.from_hex(0xA855F7),
            rect=(mx + 408.0, my + 91.0, 94.0, 26.0),
            layer=10,
        )

        ov.rounded_rect(mx + 10.0, my + 126.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # --- Section 2: Transform Active Phrase ---
        active = self._active_phrase()
        act_name = self._trunc(_display_name(active) if active else "(none)", 230.0, 9.5, mono=True, bold=True)
        ov.text(mx + 14.0, my + 134.0, f"2. TRANSFORM ACTIVE PHRASE: {act_name}", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))

        # Arpeggiate row
        ov.text(mx + 14.0, my + 158.0, "Arp", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.dropdown(
            "compose_arp_pat", "",
            [("up", "Up"), ("down", "Down"), ("updown", "Up-Down"), ("downup", "Down-Up"), ("chord", "Chord"), ("random", "Random")],
            value=self._comp_arp_pat,
            rect=(mx + 64.0, my + 151.0, 128.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_arp_rate", "",
            [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4")],
            value=self._comp_arp_rate,
            rect=(mx + 198.0, my + 151.0, 92.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_arp_oct", "",
            [("1", "1 oct"), ("2", "2 oct"), ("3", "3 oct")],
            value=self._comp_arp_oct,
            rect=(mx + 296.0, my + 151.0, 96.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_do_arp", "Arpeggiate",
            accent=C.from_hex(0x0EA5E9),
            rect=(mx + 398.0, my + 151.0, 104.0, 26.0),
            layer=10,
        )

        # Harmonize / Humanize / Repeat row
        nb.dropdown(
            "compose_harm_deg", "",
            [("3", "+3rd"), ("-3", "-3rd"), ("5", "+5th"), ("6", "+6th"), ("-6", "-6th")],
            value=self._comp_harm_deg,
            rect=(mx + 14.0, my + 185.0, 86.0, 26.0),
            layer=10,
        )
        nb.button("btn_do_harm_layer", "Harm (1 Phrase)", accent=C.from_hex(0x22C55E), rect=(mx + 106.0, my + 185.0, 124.0, 26.0), layer=10)
        nb.button("btn_do_harm_only", "Harm Voice", accent=C.from_hex(0x0D9488), rect=(mx + 236.0, my + 185.0, 94.0, 26.0), layer=10)
        nb.button("btn_do_humanize", "Humanize", accent=C.from_hex(0xF59E0B), rect=(mx + 336.0, my + 185.0, 96.0, 26.0), layer=10)
        nb.button("btn_do_repeat", "×2", accent=C.from_hex(0x6366F1), rect=(mx + 438.0, my + 185.0, 64.0, 26.0), layer=10)

        ov.rounded_rect(mx + 10.0, my + 221.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # --- Section 3: Compose 2 Phrases Into One ---
        ov.text(mx + 14.0, my + 229.0, "3. COMPOSE INTO ONE PHRASE (active + second phrase)", font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))

        phrases = self._phrases()
        partner_opts = [(p.id, self._trunc(_display_name(p), 210.0, 10.5)) for p in phrases]
        if partner_opts:
            if not self._comp_partner_id or not any(k == self._comp_partner_id for k, _ in partner_opts):
                # Default to a different phrase from active when possible
                other = next((p.id for p in phrases if active is None or p.id != active.id), phrases[0].id)
                self._comp_partner_id = other

        ov.text(mx + 14.0, my + 253.0, "With", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.dropdown(
            "compose_partner_sel", "",
            partner_opts or [("", "(none)")],
            value=self._comp_partner_id,
            rect=(mx + 56.0, my + 246.0, 276.0, 26.0),
            layer=10,
        )
        nb.dropdown(
            "compose_rhythm_mode", "",
            [("chord", "Mode: Chord"), ("arp_up", "Mode: Arp Up"), ("arp_down", "Mode: Arp Dn"), ("bass", "Mode: Bass"), ("bass_oct", "Mode: Bass-8")],
            value=self._comp_rhythm_mode,
            rect=(mx + 338.0, my + 246.0, 164.0, 26.0),
            layer=10,
        )

        nb.button("btn_do_merge", "⊕ Merge into 1 Phrase", accent=C.from_hex(0x22C55E), rect=(mx + 14.0, my + 280.0, 184.0, 28.0), layer=10)
        nb.button("btn_do_apply_rhythm", "⚡ Apply Rhythm", accent=C.from_hex(0x38BDF8), rect=(mx + 204.0, my + 280.0, 154.0, 28.0), layer=10)
        nb.button("btn_do_concat", "→ Concat", accent=C.from_hex(0x818CF8), rect=(mx + 364.0, my + 280.0, 138.0, 28.0), layer=10)

        ov.rounded_rect(mx + 10.0, my + 318.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        ov.text(
            mx + 14.0, my + 328.0,
            "All outputs are live DAG phrases · edit upstream params + ↻ Recompute · or click Thaw.",
            font_size=9.5, mono=True, color=C.from_hex(0x94A3B8),
        )
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    def _render_voice_designer_modal(self, ctx: Any, vw: float, vh: float) -> None:
        """Parametric Voice Sample Synthesizer & Timbre Designer on native `z_layer=10` (`SPEC-021` / `WRK-024`)."""
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        cx, _cw = self._content_bounds(vw)
        mw, mh = 548.0, 444.0
        mx = max(12.0, min(vw - mw - 12.0, cx + 48.0))
        my = max(52.0, min(vh - mh - 46.0, 120.0))

        sc.hit_region("vd_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=9,
            fill=C(11, 17, 32, 252), border_width=1.4, border_color=C.from_hex(0xA855F7),
        )
        ov.text(
            mx + 14.0, my + 10.0,
            "◉ Voice Sample Synthesizer & Timbre Designer",
            font_size=12.5, bold=True, color=C.from_hex(0xC084FC),
        )
        nb.button(
            "btn_close_voice_designer", "×",
            accent=C.from_hex(0x475569),
            rect=(mx + mw - 34.0, my + 7.0, 24.0, 22.0),
            layer=10,
        )
        ov.rounded_rect(mx + 10.0, my + 35.0, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))

        # 1. Synthesis Mode Tabs
        nb.segmented_tabs(
            "vd_mode_tabs",
            [("synth", "Synth (Invent New)"), ("sculpt", "Sculpt (1 Ref)"), ("morph", "Morph (A ↔ B)")],
            value=self._vd_mode,
            rect=(mx + 14.0, my + 43.0, mw - 28.0, 28.0),
            layer=10,
        )

        # 2. One-click Character Presets
        preset_specs = [
            ("neutral", "Neutral"),
            ("ethereal", "Ethereal"),
            ("smoky", "Smoky"),
            ("basso", "Basso"),
            ("crisp_pop", "Crisp Pop"),
            ("androgynous", "Androg."),
            ("gritty_rock", "Gritty"),
        ]
        px_b = mx + 14.0
        pw_b = (mw - 28.0 - 6.0 * (len(preset_specs) - 1)) / len(preset_specs)
        for pk, plbl in preset_specs:
            nb.button(f"btn_vd_preset_{pk}", plbl, accent=C.from_hex(0x334155), rect=(px_b, my + 79.0, pw_b, 24.0), layer=10)
            px_b += pw_b + 6.0

        # 3. Source Reference Pickers (for `sculpt` and `morph`; scrollable Dropdowns!)
        y_cur = my + 111.0
        lib = list_voice_library()
        lib_opts = [(p, self._trunc(lbl, 196.0, 10.0)) for p, lbl in lib] or [("", "(no clips in models/voices)")]
        if lib and not any(p == self._vd_source_a for p, _ in lib_opts):
            self._vd_source_a = lib[0][0]
        if lib and not any(p == self._vd_source_b for p, _ in lib_opts):
            self._vd_source_b = lib[min(1, len(lib) - 1)][0]

        if self._vd_mode == "synth":
            ov.rounded_rect(mx + 14.0, y_cur, mw - 28.0, 32.0, corner_radius=6, fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B))
            ov.text(
                mx + 24.0, y_cur + 9.0,
                "Pure Glottal + 5-Formant Finnish Vowel Synth (a·e·i·o·u·ä·ö) — 0 recordings needed",
                font_size=10.0, mono=True, color=C.from_hex(0x7DD3FC),
            )
            y_cur += 40.0
        else:
            half_w = (mw - 36.0) * 0.5
            nb.dropdown("vd_source_a", "Ref A", lib_opts, value=self._vd_source_a, rect=(mx + 14.0, y_cur, half_w if self._vd_mode == "morph" else (mw - 28.0), 28.0), layer=10)
            if self._vd_mode == "morph":
                nb.dropdown("vd_source_b", "Ref B", lib_opts, value=self._vd_source_b, rect=(mx + 22.0 + half_w, y_cur, half_w, 28.0), layer=10)
            y_cur += 36.0

        ov.rounded_rect(mx + 10.0, y_cur, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        y_cur += 8.0

        # 4. Two-Column Precision Timbre Sliders (all `layer=10`)
        col_w = (mw - 40.0) * 0.5
        col_l = mx + 14.0
        col_r = mx + 26.0 + col_w
        sl_h = 46.0
        nb.slider("vd_formant", "Formant Shift (st)", -6.0, 6.0, value=self._vd_formant, step=0.1, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_grit", "Grit / Rasp", 0.0, 1.0, value=self._vd_grit, step=0.02, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 6.0

        nb.slider("vd_pitch", "Pitch Bias (st)", -12.0, 12.0, value=self._vd_pitch, step=0.5, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_bright", "Brightness / Presence", -1.0, 1.0, value=self._vd_bright, step=0.05, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 6.0

        nb.slider("vd_breath", "Breathiness", 0.0, 1.0, value=self._vd_breath, step=0.02, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_warmth", "Chest Warmth", -1.0, 1.0, value=self._vd_warmth, step=0.05, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 6.0

        if self._vd_mode == "morph":
            nb.slider("vd_morph", "Morph Blend (A ↔ B)", 0.0, 1.0, value=self._vd_morph, step=0.02, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        else:
            nb.slider("vd_vib", "Vibrato Depth (cents)", 0.0, 50.0, value=self._vd_vib, step=1.0, rect=(col_l, y_cur, col_w, sl_h), layer=10)
        nb.slider("vd_nasal", "Nasality", -1.0, 1.0, value=self._vd_nasal, step=0.05, rect=(col_r, y_cur, col_w, sl_h), layer=10)
        y_cur += sl_h + 10.0

        ov.rounded_rect(mx + 10.0, y_cur, mw - 20.0, 1.0, fill=C.from_hex(0x1E293B))
        y_cur += 10.0

        # 5. Synthesize & Bind + Audition Actions
        nb.button("btn_vd_synth", "✦ Synthesize & Bind to Voice", accent=C.from_hex(0x22C55E), rect=(mx + 14.0, y_cur, 268.0, 30.0), layer=10)
        nb.button("btn_vd_audition", "▶ Audition Ref", accent=C.from_hex(0x38BDF8), rect=(mx + 290.0, y_cur, 134.0, 30.0), layer=10)
        nb.button("btn_close_voice_designer_ok", "Done", accent=C.from_hex(0x475569), rect=(mx + 432.0, y_cur, 102.0, 30.0), layer=10)

        voice = self._active_voice()
        vname = _display_name(voice) if voice else "(no voice)"
        footer = self._vd_last_info or f"Target Voice: {vname} · 48 kHz dry -1 dBFS WAV stored in DAG"
        ov.text(mx + 14.0, my + mh - 20.0, self._trunc(footer, mw - 28.0, 9.5, mono=True), font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    def _render_command_bar(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        # Optional Transcript Drawer above Command Bar
        if self.show_transcript:
            dw = min(560.0, vw - 24.0)
            dh = 204.0
            dx = vw - dw - 12.0
            dy = vh - dh - 44.0
            sc.rounded_rect(
                dx, dy, dw, dh, corner_radius=8,
                fill=C(11, 17, 32, 246), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
            sc.text(
                dx + 12, dy + 8,
                f"Command Transcript (.ss) · {len(self.bus.transcript)} entries",
                font_size=11.5, bold=True, color=C.from_hex(0x38BDF8),
            )
            recent = self.bus.transcript[-7:]
            ty = dy + 32.0
            if not recent:
                sc.text(dx + 12, ty, "No commands executed yet.", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
            for entry in recent:
                tag_col = C.from_hex(0x22C55E if entry.ok else 0xEF4444)
                prefix = "OK " if entry.ok else "ERR"
                sc.text(dx + 12, ty, f"#{entry.seq:02d} {prefix}", font_size=10.0, mono=True, bold=True, color=tag_col)
                sc.text(
                    dx + 68, ty,
                    entry.line[:68],
                    font_size=10.0, mono=True, color=C.from_hex(0xE2E8F0), max_width=dw - 80,
                )
                ty += 22.0

        # Bottom Command Bar strip (leaves clean clearance for bottom-right MINIMAP on Canvas view)
        by = vh - 38.0
        right_pad = 244.0 if self.view_mode == "canvas" else 12.0
        bar_w = max(360.0, vw - 6.0 - right_pad)
        sc.rounded_rect(
            6, by - 2, bar_w, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        sc.text(14, by + 7, ">", font_size=12.5, mono=True, bold=True, color=C.from_hex(0x38BDF8))
        bar_right = 6.0 + bar_w
        log_w = 104.0
        run_w = 54.0
        log_rect = (bar_right - log_w - 6.0, by + 1.0, log_w, 28.0)
        run_rect = (log_rect[0] - run_w - 6.0, by + 1.0, run_w, 28.0)
        cmd_rect = (30.0, by + 1.0, max(160.0, run_rect[0] - 36.0), 28.0)
        nb.text_input(
            "cmd_bar",
            "",
            value=self._cmd_input,
            placeholder="Type command (e.g. bpm 128 · phrase.transpose phrase_piano semitones=-12 · undo) + Enter",
            rect=cmd_rect,
        )
        nb.button("btn_cmd_run", "Run", accent=C.from_hex(0x0284C7), rect=run_rect)
        lbl = "Hide Log" if self.show_transcript else f"Log ({len(self.bus.transcript)})"
        nb.button("btn_toggle_log", lbl, accent=C.from_hex(0x475569), rect=log_rect)

    def _render_context_menu(self, ctx: Any, vw: float, vh: float) -> None:
        menu = self._context_menu
        if not menu:
            ctx.patch_overlay("modal_popover", [], z_layer=10)
            return
        nid = str(menu["node_id"])
        if nid not in self.controller.graph:
            self._context_menu = None
            ctx.patch_overlay("modal_popover", [], z_layer=10)
            return
        node = self.controller.graph.get(nid)
        items: list[tuple[str, str, int]] = menu["items"]
        mx, my, mw, mh = menu["rect"]
        nb = self.notebook
        sc = ctx.screen
        ov = self.gesso.ScreenCanvas()
        C = self.gesso.Color

        # Modal layer=10 backdrop automatically occludes all lower-layer widgets & hit regions (`SPEC-021`)
        sc.hit_region("ctx_backdrop", 0.0, 0.0, vw, vh, capture_drag=False, layer=10)

        # Menu container painted in z_layer=10 overlay cleanly above all base widgets
        ov.rounded_rect(
            mx, my, mw, mh, corner_radius=8,
            fill=C(11, 17, 32, 250), border_width=1.4, border_color=C.from_hex(0x38BDF8),
        )
        # Provenance header
        status_tag = (
            "STALE"
            if self.controller.graph.is_stale(nid)
            else ("DERIVED" if node.is_derived else ("THAWED" if node.is_thawed else "MUTABLE"))
        )
        status_col = (
            0xEF4444
            if status_tag == "STALE"
            else (0xF59E0B if status_tag == "DERIVED" else (0x818CF8 if status_tag == "THAWED" else 0x22C55E))
        )
        ov.text(
            mx + 12, my + 8,
            self._trunc(_display_name(node), mw - 96.0, 12.0, bold=True),
            font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC),
        )
        ov.rounded_rect(mx + mw - 76, my + 7, 66, 18, corner_radius=4, fill=C.from_hex(status_col))
        ov.text(mx + mw - 70, my + 10, status_tag, font_size=9.5, mono=True, bold=True, color=C.from_hex(0x0B1020))

        tags = self.controller.graph.tags_for_node(nid)
        tag_str = f" · #{', #'.join(tags)}" if tags else ""
        ov.text(
            mx + 12, my + 28,
            self._trunc(f"{node.kind} · {nid}{tag_str}", mw - 24.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0x94A3B8),
        )
        ov.rounded_rect(mx + 8, my + 44, mw - 16, 1.0, fill=C.from_hex(0x1E293B))

        # Inline Name input + Save button (name/share or rename any node in place!)
        nb.text_input(
            "ctx_rename_input",
            "",
            value=self._ctx_rename_val,
            placeholder="Name to share...",
            rect=(mx + 8.0, my + 50.0, mw - 80.0, 26.0),
            layer=10,
        )
        nb.button(
            "btn_ctx_rename_save",
            "Save",
            accent=C.from_hex(0x0284C7),
            rect=(mx + mw - 66.0, my + 50.0, 58.0, 26.0),
            layer=10,
        )

        # Optional "Replace with Named" dropdown + apply button (same-kind cycle-safe named nodes)
        replace_opts: list[tuple[str, str]] = menu.get("replace_opts") or []
        if replace_opts:
            if not self._ctx_replace_target or not any(k == self._ctx_replace_target for k, _ in replace_opts):
                self._ctx_replace_target = replace_opts[0][0]
            nb.dropdown(
                "ctx_replace_sel",
                "Use",
                replace_opts,
                value=self._ctx_replace_target,
                rect=(mx + 8.0, my + 82.0, mw - 86.0, 26.0),
                layer=10,
            )
            nb.button(
                "btn_ctx_replace_apply",
                "⇄ Use",
                accent=C.from_hex(0x38BDF8),
                rect=(mx + mw - 72.0, my + 82.0, 64.0, 26.0),
                layer=10,
            )

        actions_y = float(menu.get("actions_y", 86.0))
        ov.rounded_rect(mx + 8, my + actions_y - 4.0, mw - 16, 1.0, fill=C.from_hex(0x1E293B))

        iy = my + actions_y
        row_step = float(menu.get("row_step", 32.0))
        btn_h = 24.0 if row_step < 30.0 else 27.0
        for idx, (label, cmd_line, accent_hex) in enumerate(items[:16]):
            verb_hint = cmd_line.split(" ")[0]
            btn_text = f"{label}   [{verb_hint}]"
            nb.button(
                f"ctx_item_{idx}",
                btn_text,
                accent=C.from_hex(accent_hex),
                rect=(mx + 8.0, iy, mw - 16.0, btn_h),
                layer=10,
            )
            iy += row_step
        ctx.patch_overlay("modal_popover", ov, z_layer=10)

    # --- Revolver Chamber Strip + Provenance Lineage Bar (`SPEC-016`) ---

    def _render_revolver_bar(self, ctx: Any, vw: float, focal: Node | None) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        sc.rounded_rect(
            12, 50, vw - 24, 30, corner_radius=6,
            fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        back_rect = (16.0, 52.0, 82.0, 26.0)
        nb.button("btn_back_canvas", "☍ Lineage", accent=C.from_hex(0x334155), rect=back_rect)

        cx = 104.0
        # Revolver chambers: each kind remembers its own chambered node; left-click rotates, right-click opens menu!
        chambers: list[tuple[str, str]] = [
            ("phrase", "♪ Phrase"),
            ("voice", "◈ Voice"),
            ("realization", "◉ Take"),
            ("track", "▤ Track"),
            ("mix_board", "⊞ Mixer"),
            ("score", "♬ Score"),
        ]
        focal_kind = focal.kind if focal is not None else ""
        for kind, lbl in chambers:
            has_any = bool(g.nodes(kind=kind))
            chamber_node = self._chamber_node(kind)
            is_active = focal_kind == kind
            cw = 88.0 if kind in ("phrase", "voice") else 76.0
            can_click = has_any or chamber_node is not None or kind == "score"
            fill_hex = 0x0284C7 if is_active else (0x111827 if can_click else 0x0A101D)
            bdr_hex = 0x38BDF8 if is_active else (0x334155 if can_click else 0x1E293B)
            txt_hex = 0xF8FAFC if is_active else (0xCBD5E1 if has_any else (0x94A3B8 if kind == "score" else 0x475569))
            sc.rounded_rect(
                cx, 53, cw, 24, corner_radius=5,
                fill=C.from_hex(fill_hex), border_width=1.2 if is_active else 1.0, border_color=C.from_hex(bdr_hex),
            )
            sc.text(cx + 8, 59, lbl, font_size=10.5, mono=True, bold=is_active, color=C.from_hex(txt_hex))
            if can_click:
                sc.hit_region(f"revolver:{kind}", cx, 53, cw, 24, capture_drag=False, cursor="pointer")
            cx += cw + 5.0

        # Divider between Revolver cylinder and Focal Node Provenance Lineage
        sc.rounded_rect(cx + 2, 54, 1.5, 22, fill=C.from_hex(0x334155))
        cx += 10.0

        if focal is None:
            sc.text(cx, 59, "No focal node", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
            return

        up_ids = list(g.upstream(focal.id, recursive=False, include_structural=True))
        down_ids = list(g.downstream(focal.id, recursive=False))

        def _draw_chip(nid: str, *, active: bool = False) -> None:
            nonlocal cx
            if nid not in g or cx > vw - 120.0:
                return
            node = g.get(nid)
            q_st = self.render_node_status(nid)
            q_pre = "◌ " if q_st == "rendering" else ("↻ " if q_st == "queued" else ("ƒ " if node.is_derived else ""))
            raw_lbl = f"{q_pre}{_display_name(node)}"
            lbl = (raw_lbl[:17] + "…") if len(raw_lbl) > 18 else raw_lbl
            cw = max(68.0, min(168.0, len(lbl) * 6.8 + 18.0))
            if cx + cw > vw - 18.0:
                return
            if q_st == "rendering":
                fill_hex, bdr_hex = 0x2E1065, 0xC084FC
            elif q_st == "queued":
                fill_hex, bdr_hex = 0x172554, 0x38BDF8
            else:
                fill_hex = 0x1E3A5F if active else (0x1F1A12 if node.is_derived else 0x111827)
                bdr_hex = 0x38BDF8 if active else (0xF59E0B if node.is_derived else 0x334155)
            sc.rounded_rect(
                cx, 53, cw, 24, corner_radius=5,
                fill=C.from_hex(fill_hex), border_width=1.4 if (active or q_st) else 1.0, border_color=C.from_hex(bdr_hex),
            )
            sc.text(
                cx + 7, 59, lbl,
                font_size=10.0, mono=True, bold=(active or bool(q_st)),
                color=C.from_hex(0xE9D5FF if q_st == "rendering" else (0xBAE6FD if q_st == "queued" else (0xF8FAFC if active else 0xCBD5E1))),
            )
            sc.hit_region(f"crumb:{nid}", cx, 53, cw, 24, capture_drag=False, cursor="pointer")
            cx += cw + 5.0

        for uid in up_ids[:1]:
            _draw_chip(uid)
            if cx + 16.0 < vw - 24.0:
                sc.text(cx - 1, 59, "→", font_size=10.5, color=C.from_hex(0x64748B))
                cx += 13.0

        _draw_chip(focal.id, active=True)

        if down_ids and cx + 80.0 < vw - 24.0:
            sc.text(cx - 1, 59, "→", font_size=10.5, color=C.from_hex(0x64748B))
            cx += 13.0
            _draw_chip(down_ids[0])

    # --- Collapsible Left DAG Outliner Rail (`WRK-020`) ---

    def _hygiene_counts(self) -> tuple[int, int, int]:
        """O(1) cached `(active_stale_count, unused_takes_count, unnamed_count)` keyed by `graph.version` (`BUG-028`)."""
        g = self.controller.graph
        ver = g.version
        if self._hygiene_cache_ver == ver:
            return self._hygiene_cache
        all_nodes = g.nodes()
        in_use_ids = self.controller.runner.compute_in_use_ids(g)
        stale_all = g.stale_nodes()
        active_stale = sum(1 for nid in stale_all if nid in in_use_ids)
        unused_takes = sum(
            1 for n in all_nodes
            if n.kind == "realization" and n.is_derived and n.id not in in_use_ids and not n.is_named
        )
        unnamed = sum(1 for n in all_nodes if not n.is_named)
        self._hygiene_cache = (active_stale, unused_takes, unnamed)
        self._hygiene_cache_ver = ver
        return self._hygiene_cache

    def _get_wasm_cartridges(self, *, force: bool = False) -> list[WasmCartridge]:
        """Cached WASM cartridge list (avoids re-reading/hashing `.wasm` binaries from disk every UI frame — `BUG-028`)."""
        now = time.monotonic()
        if not force and self._wasm_cart_cache is not None and (now - self._wasm_cart_cache_ts) < 5.0:
            return self._wasm_cart_cache
        self._wasm_cart_cache = discover_cartridges()
        self._wasm_cart_cache_ts = now
        return self._wasm_cart_cache

    def _get_wasm_fx_cartridges(self, *, force: bool = False) -> list[WasmFxCartridge]:
        """Cached Gestate WASM FX cartridge list (`WRK-037` / `SPEC-033`)."""
        now = time.monotonic()
        if not force and self._wasm_fx_cart_cache is not None and (now - self._wasm_fx_cart_cache_ts) < 5.0:
            return self._wasm_fx_cart_cache
        self._wasm_fx_cart_cache = discover_fx_cartridges()
        self._wasm_fx_cart_cache_ts = now
        return self._wasm_fx_cart_cache

    def _render_outliner_rail(self, ctx: Any, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        stale_n, unused_n, _unnamed_n = self._hygiene_counts()

        ox, oy, ow, oh = 12.0, 84.0, OUTLINER_W, max(240.0, vh - 128.0)
        sc.rounded_rect(
            ox, oy, ow, oh, corner_radius=8,
            fill=C.from_hex(0x0D1526), border_width=1.1, border_color=C.from_hex(0x1E293B),
        )
        sc.text(ox + 9, oy + 9, "DAG", font_size=11.5, bold=True, color=C.from_hex(0x38BDF8))

        # Compact hygiene actions right in the Outliner header
        for wid, lbl, acc, rect in [
            ("btn_refresh_stale", f"↻{stale_n}", 0xA855F7 if stale_n else 0x475569, (ox + 72.0, oy + 5.0, 36.0, 22.0)),
            ("btn_prune_unused", f"×{unused_n}", 0x64748B, (ox + 112.0, oy + 5.0, 34.0, 22.0)),
            ("btn_outliner_hidden", "Hid", 0x0284C7 if self.show_hidden_nodes else 0x334155, (ox + 150.0, oy + 5.0, 36.0, 22.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        sc.rounded_rect(ox + 8, oy + 31, ow - 16, 1.0, fill=C.from_hex(0x1E293B))

        # Search input + Quick Filter/Sort Strip (`WRK-049`)
        has_q = bool(self._outliner_search.strip())
        nb.text_input(
            "outliner_search_in",
            "",
            value=self._outliner_search,
            placeholder="Filter DAG...",
            rect=(ox + 6.0, oy + 35.0, (ow - 32.0) if has_q else (ow - 12.0), 22.0),
        )
        if has_q:
            nb.button("btn_outliner_search_clr", "×", accent=C.from_hex(0x475569), rect=(ox + ow - 24.0, oy + 35.0, 18.0, 22.0))

        fw3 = (ow - 18.0) / 3.0
        for fi, (fwid, flbl, facc) in enumerate([
            ("btn_outliner_takes_only", "Takes", 0x0284C7 if self._outliner_only_takes else 0x1E293B),
            ("btn_outliner_unplaced", "Unpl", 0x15803D if self._outliner_only_unplaced else 0x1E293B),
            ("btn_outliner_sort", "New↓" if self._outliner_newest_first else "A–Z", 0x4338CA if self._outliner_newest_first else 0x334155),
        ]):
            nb.button(fwid, flbl, accent=C.from_hex(facc), rect=(ox + 6.0 + fi * (fw3 + 3.0), oy + 60.0, fw3, 20.0))

        active_tr_now = self._active_track()
        placed_take_ids: set[str] = set()
        if active_tr_now is not None:
            for cl in active_tr_now.payload.get("clips") or ():
                sid = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if sid:
                    placed_take_ids.add(sid)

        q_low = self._outliner_search.strip().lower()

        def _matches_search(node: Node) -> bool:
            if not q_low:
                return True
            if q_low in _display_name(node).lower() or q_low in node.id.lower() or q_low in node.kind.lower():
                return True
            if node.kind == "realization" and node.is_derived and node.origin is not None:
                for key_in in ("phrase", "voice", "track", "board"):
                    for ref_id in node.origin.inputs.get(key_in) or ():
                        if ref_id in g and q_low in _display_name(g.get(ref_id)).lower():
                            return True
            return False

        def _sort_items(items: list[Node], kind_group: str) -> list[Node]:
            if kind_group in ("TAKES", "PHRASES"):
                if self._outliner_newest_first:
                    return list(reversed(items))
                return sorted(items, key=lambda n: _display_name(n).lower())
            return items

        if self._outliner_only_takes:
            all_groups: list[tuple[str, list[Node]]] = [
                ("TAKES", list(g.nodes(kind="realization"))),
                ("TRACKS", list(g.nodes(kind="track"))),
            ]
        else:
            all_groups = [
                ("PHRASES", list(g.nodes(kind="phrase"))),
                ("SCORES", list(g.nodes(kind="score"))),
                ("VOICES", list(g.nodes(kind="voice"))),
                ("TAKES", list(g.nodes(kind="realization"))),
                ("TRACKS", list(g.nodes(kind="track"))),
                ("MIXERS", [*g.nodes(kind="mix_board"), *g.nodes(kind="mix_channel"), *g.nodes(kind="fx_chain")]),
                ("VALUES", [
                    n for n in (*g.nodes(kind="decimal"), *g.nodes(kind="text"), *g.nodes(kind="curve"))
                    if self.show_hidden_nodes or n.is_named or g.tags_for_node(n.id)
                ]),
            ]

        flat_rows: list[tuple[str, str, Node | None]] = []
        for title, items in all_groups:
            vis_items = [
                n for n in _sort_items(items, title)
                if (self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "score", "voice", "realization", "track", "mix_board") or g.tags_for_node(n.id))
                and _matches_search(n)
            ]
            if title == "TAKES" and self._outliner_only_unplaced and active_tr_now is not None:
                vis_items = [n for n in vis_items if n.id not in placed_take_ids]
            if not vis_items:
                continue
            is_collapsed = (title in self._outliner_collapsed) and not q_low
            chev = "▸" if is_collapsed else "▾"
            flat_rows.append((title, f"{chev} {title} ({len(vis_items)})", None))
            if not is_collapsed:
                for n in vis_items:
                    flat_rows.append((title, "", n))

        list_y = oy + 84.0
        footer_h = 28.0
        list_h = max(60.0, oh - 90.0 - footer_h)
        row_h = 24.0
        max_vis = max(1, int(list_h // row_h))
        max_scroll = max(0, len(flat_rows) - max_vis)
        self._outliner_scroll = max(0, min(self._outliner_scroll, max_scroll))

        sc.hit_region("outliner_scroll", ox, list_y, ow, list_h, capture_drag=False, capture_wheel=True)

        sb_w = 6.0 if max_scroll > 0 else 0.0
        row_w = ow - 12.0 - sb_w
        focal_now = self._focal_node()
        can_add_to_track = (
            self.view_mode == "editor"
            and focal_now is not None
            and focal_now.kind == "track"
            and focal_now.is_editable
        )

        sc.push_clip(ox + 2, list_y, ow - 4 - sb_w, list_h)
        ry = list_y
        for sec_title, heading, node in flat_rows[self._outliner_scroll : self._outliner_scroll + max_vis + 1]:
            if ry + 14.0 > list_y + list_h:
                break
            if node is None:
                sc.rounded_rect(ox + 6, ry + 2, row_w, row_h - 4, corner_radius=3, fill=C.from_hex(0x0F1B2E))
                sc.text(ox + 10, ry + 5, heading, font_size=9.5, mono=True, bold=True, color=C.from_hex(0x94A3B8))
                sc.hit_region(f"outliner_sec:{sec_title}", ox + 6, ry + 1, row_w, row_h - 2, capture_drag=False, cursor="pointer")
            else:
                is_focal = node.id == self.focal_node_id
                is_chamber = self.selection_by_kind.get(node.kind) == node.id
                q_st = self.render_node_status(node.id)
                stale = g.is_stale(node.id)
                is_empty_ph = node.kind == "realization" and bool(node.payload.get("pending"))
                is_unplaced_take = (
                    can_add_to_track
                    and node.kind == "realization"
                    and not is_empty_ph
                    and node.id not in placed_take_ids
                )
                if q_st == "rendering":
                    fill_hex, bdr_hex = 0x2E1065, 0xC084FC
                    prefix, pre_col = "◌", 0xC084FC
                elif q_st == "queued":
                    fill_hex, bdr_hex = 0x172554, 0x38BDF8
                    prefix, pre_col = "↻", 0x38BDF8
                else:
                    fill_hex = 0x1E3A5F if is_focal else (0x131D31 if is_chamber else 0x0B1220)
                    bdr_hex = 0x38BDF8 if is_focal else (0x22C55E if is_unplaced_take else (0x334155 if is_chamber else 0x162033))
                    prefix = (
                        "○" if is_empty_ph
                        else ("!" if stale else ("●" if is_unplaced_take else ("ƒ" if node.is_derived else ("▸" if is_focal else ("·" if is_chamber else " ")))))
                    )
                    pre_col = (
                        0x94A3B8 if is_empty_ph
                        else (0xEF4444 if stale else (0x4ADE80 if is_unplaced_take else (0xFBBF24 if node.is_derived else (0x38BDF8 if is_focal else 0x64748B))))
                    )

                # Show green `+` button on eligible TAKES & TRACKS when an editable Track is open!
                show_add_btn = False
                if can_add_to_track and focal_now is not None and node.kind in ("realization", "track") and node.id != focal_now.id:
                    if node.kind == "realization":
                        show_add_btn = True
                    else:
                        # Cycle-safe check: only allow nesting tracks that don't already contain `focal_now`
                        show_add_btn = focal_now.id not in g.upstream(node.id, recursive=True, include_structural=True)

                add_btn_w = 22.0 if show_add_btn else 0.0
                body_w = row_w - add_btn_w
                sc.rounded_rect(
                    ox + 6, ry + 1, body_w, row_h - 3, corner_radius=4,
                    fill=C.from_hex(fill_hex), border_width=1.2 if (is_focal or is_chamber or q_st) else 0.5,
                    border_color=C.from_hex(bdr_hex),
                )
                sc.text(ox + 10, ry + 5, prefix, font_size=10.0, mono=True, bold=True, color=C.from_hex(pre_col))
                raw_n = _display_name(node)
                shown = self._trunc(raw_n, body_w - 22.0, 10.0, mono=True, bold=(is_focal or bool(q_st)))
                sc.text(
                    ox + 22, ry + 5, shown,
                    font_size=10.0, mono=True, bold=(is_focal or bool(q_st)),
                    color=C.from_hex(0xE9D5FF if q_st == "rendering" else (0xBAE6FD if q_st == "queued" else (0xF8FAFC if is_focal else 0xCBD5E1))),
                )
                sc.hit_region(f"outliner:{node.id}", ox + 6, ry + 1, body_w, row_h - 3, capture_drag=False, cursor="pointer")
                if show_add_btn:
                    ax = ox + 6 + body_w + 2.0
                    sc.rounded_rect(
                        ax, ry + 2, 19.0, row_h - 5, corner_radius=4,
                        fill=C.from_hex(0x16A34A), border_width=1.0, border_color=C.from_hex(0x4ADE80),
                    )
                    sc.text(ax + 5.5, ry + 4.5, "+", font_size=11.0, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
                    sc.hit_region(f"outliner_add:{node.id}", ax, ry + 1, 20.0, row_h - 3, capture_drag=False, cursor="pointer")
            ry += row_h
        sc.pop_clip()

        # Visible scrollbar thumb when Outliner overflows vertically (`BUG-023`)
        if max_scroll > 0:
            track_x = ox + ow - 6.0
            track_h = list_h - 4.0
            sc.rounded_rect(track_x, list_y + 2.0, 4.0, track_h, corner_radius=2.0, fill=C.from_hex(0x0A101E))
            thumb_h = max(22.0, track_h * (max_vis / max(1, len(flat_rows))))
            thumb_y = list_y + 2.0 + (self._outliner_scroll / max(1, max_scroll)) * max(0.0, track_h - thumb_h)
            sc.rounded_rect(track_x, thumb_y, 4.0, thumb_h, corner_radius=2.0, fill=C.from_hex(0x38BDF8))

        # Compact Outliner footer: 1-click self-contained project bundle (`WRK-034` / `SPEC-042`)
        nb.button(
            "btn_project_bundle",
            "⊞ Bundle Project",
            accent=C.from_hex(0x1E293B),
            rect=(ox + 6.0, oy + oh - 25.0, ow - 12.0, 20.0),
        )

    # --- Kind-Driven Editor Dispatch (`SPEC-016` §2) ---

    def _render_focused_editor(self, ctx: Any, vw: float, vh: float) -> None:
        focal = self._focal_node()
        self._render_revolver_bar(ctx, vw, focal)
        if self.show_outliner:
            self._render_outliner_rail(ctx, vh)
        if focal is None:
            return
        if focal.kind == "phrase":
            self._render_phrase_editor(ctx, vw, vh)
        elif focal.kind == "score":
            self._render_score_editor(ctx, vw, vh, focal)
        elif focal.kind == "voice":
            self._render_voice_editor(ctx, vw, vh, focal)
        elif focal.kind == "realization":
            self._render_realization_editor(ctx, vw, vh, focal)
        elif focal.kind == "track":
            self._render_track_editor(ctx, vw, vh, focal)
        elif focal.kind in ("mix_board", "mix_channel", "fx_chain"):
            self._render_mixer_editor(ctx, vw, vh, focal)
        elif focal.kind in ("decimal", "text"):
            self._render_value_editor(ctx, vw, vh, focal)
        elif focal.kind == "curve":
            self._render_curve_editor(ctx, vw, vh, focal)
        else:
            self._render_generic_node_editor(ctx, vw, vh, focal)

    def _active_wasm_cartridge(self, voice: Node) -> WasmCartridge | None:
        mref = str(voice.payload.get("model_ref", "")).strip()
        carts = self._get_wasm_cartridges()
        for c in carts:
            if c.id == mref:
                return c
        return carts[0] if carts else None

    def _voice_caption_text(self, voice: Node) -> str:
        cid = voice.payload.get("caption_node_id")
        if cid and str(cid) in self.controller.graph:
            return self.controller.graph.get(str(cid)).as_text()
        return str(voice.payload.get("caption", ""))

    def _render_voice_editor(self, ctx: Any, vw: float, vh: float, voice: Node) -> None:
        """Kind Editor for `voice` nodes (`SPEC-016` §2): Engine, Model, Caption, Timbre Ref (`file_drop`), & Test Render."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        phrase = self._active_phrase()

        # Toolbar
        cx, cw = self._content_bounds(vw)
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        v_opts = [
            (v.id, (_display_name(v)[:18] + "…") if len(_display_name(v)) > 19 else _display_name(v))
            for v in self._voices()
        ]
        v_sel_r = (cx + 6.0, 87.0, 198.0, 28.0)
        nb.dropdown("voice_ed_sel", "Voice", v_opts, value=voice.id, rect=v_sel_r)
        sc.hit_region(f"node:{voice.id}", *v_sel_r, capture_drag=False)

        v_ren_r = (cx + 210.0, 87.0, 146.0, 28.0)
        nb.text_input("voice_ed_rename", "", value=_display_name(voice), placeholder="Rename voice...", rect=v_ren_r)

        new_v_r = (cx + 362.0, 87.0, 76.0, 28.0)
        nb.button("btn_new_voice", "+ Voice", accent=C.from_hex(0x38BDF8), rect=new_v_r)
        nb.button(
            "btn_open_voice_designer",
            "◉ Designer",
            accent=C.from_hex(0x7C3AED if self.show_voice_designer else 0xA855F7),
            rect=(cx + 444.0, 87.0, 96.0, 28.0),
        )

        # Right side: Test Guide & Test Render against chambered Phrase + Seed
        seed_node = self._ensure_seed_node()
        seed_derived = seed_node.is_derived
        seed_box = (vw - 292.0, 86.0, 74.0, 30.0)
        sc.rounded_rect(
            *seed_box, corner_radius=5,
            fill=C.from_hex(0x1E1B12 if seed_derived else 0x0F172A),
            border_width=1.0, border_color=C.from_hex(0xF59E0B if seed_derived else 0x334155),
        )
        sc.text(vw - 288.0, 95.0, "ƒ#" if seed_derived else "#", font_size=10.0, mono=True, color=C.from_hex(0xFBBF24 if seed_derived else 0x94A3B8))
        seed_r = (vw - 268.0, 87.0, 48.0, 28.0)
        nb.text_input("seed_input", "", value=str(self.seed_value), rect=seed_r)
        sc.hit_region(f"node:{seed_node.id}", *seed_box, capture_drag=False, cursor="pointer")

        q_cnt = self.render_queue_count()
        guide_lbl = "⚡ WASM" if self._active_wasm_voice() is not None else "⚡ Guide"
        for wid, lbl, acc, rect in [
            ("btn_roll_seed", "Rnd", 0x64748B, (vw - 212.0, 87.0, 38.0, 28.0)),
            ("btn_preview_guide", guide_lbl, 0x10B981 if guide_lbl == "⚡ WASM" else 0x22C55E, (vw - 168.0, 87.0, 74.0, 28.0)),
            (
                "btn_render_voice",
                f"✦ +Q ({q_cnt})" if q_cnt > 0 else "✦ Render",
                0x7C3AED if q_cnt > 0 else 0xA855F7,
                (vw - 88.0, 87.0, 76.0, 28.0),
            ),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        # Left Panel: Voice Profile, Engine, Model & Zero-Shot Reference Audio Drop Zone
        lx = cx
        ly = 124.0
        lw = max(400.0, (cw - 12.0) * 0.58)
        lh = max(280.0, vh - ly - 48.0)
        sc.rounded_rect(
            lx, ly, lw, lh, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(lx + 14, ly + 12, f"Voice & Instrument Profile · {voice.id}", font_size=13.0, bold=True, color=C.from_hex(0xF8FAFC))
        stale_v_takes = [
            nid
            for nid in self.controller.graph.downstream(voice.id, recursive=False)
            if nid in self.controller.graph
            and self.controller.graph.is_stale(nid)
            and self.controller.graph.get(nid).kind == "realization"
            and str(getattr(self.controller.graph.get(nid).origin, "command", "")).startswith("audio.render.")
            and str(getattr(self.controller.graph.get(nid).origin, "command", "")) != "audio.render.guide_synth"
        ]
        if stale_v_takes:
            nb.button(
                "btn_voice_refresh_takes",
                f"↻ Sync {len(stale_v_takes)} Take{'s' if len(stale_v_takes) != 1 else ''}",
                accent=C.from_hex(0xD97706),
                rect=(lx + lw - 142.0, ly + 7.0, 128.0, 24.0),
            )

        role = str(voice.payload.get("role", "instrument"))
        eng = str(voice.payload.get("engine_id", "stem_synth"))
        model_ref = str(voice.payload.get("model_ref", ""))
        dp = dict(voice.payload.get("default_params") or {})
        ref_path = str(voice.payload.get("reference_audio_path") or "")
        if self._voice_ref_node_id != voice.id:
            self._voice_ref_node_id = voice.id
            self._voice_ref_buf = ref_path

        # 1. Engine FIRST (drives Model/Instrument choices and auto-forces Role when obvious)
        sc.text(lx + 14, ly + 46, "Engine", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
        eng_r = (lx + 110.0, ly + 40.0, min(296.0, lw - 126.0), 28.0)
        nb.dropdown(
            "voice_engine_sel",
            "",
            [
                ("stem_synth", "Stem Synth v1 (58.5M · 12 Inst)"),
                ("finnish_svs", "Finnish SVS 2.0 (78.9M · Vocal)"),
                ("wasm_synth", "WASM Synth Cartridge (Gestate)"),
                ("guide_synth", "Guide Synth (Instant)"),
                ("acestep", "ACE-Step 1.5 Dual-LoRA (Legacy 4B)"),
            ],
            value=eng,
            rect=eng_r,
        )

        # 2. Instrument (Stem Synth) | Cartridge (WASM Synth) | Model (SVS / ACE-Step / Guide)
        active_cart: WasmCartridge | None = None
        if eng == "stem_synth":
            sc.text(lx + 14, ly + 86, "Instrument", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            cur_inst = resolve_stem_instrument(
                str(dp.get("instrument", "")).strip()
                or (model_ref if model_ref != DEFAULT_STEM_MODEL_REF else "")
                or "piano"
            )
            inst_opts = [(ic, ic.replace("_", " ").title()) for ic in STEM_INSTRUMENTS]
            inst_r = (lx + 110.0, ly + 80.0, min(220.0, lw - 210.0), 28.0)
            nb.dropdown("voice_stem_inst_sel", "", inst_opts, value=cur_inst, rect=inst_r)
            sc.text(
                inst_r[0] + inst_r[2] + 10.0, ly + 88,
                f"{DEFAULT_STEM_MODEL_REF}.pt",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
        elif eng == "wasm_synth":
            sc.text(lx + 14, ly + 86, "Cartridge", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            carts = self._get_wasm_cartridges()
            active_cart = self._active_wasm_cartridge(voice)
            cart_opts = [(c.id, f"{c.name} ({c.wasm_path.stat().st_size / 1024.0:.0f} KB)") for c in carts]
            if not cart_opts:
                cart_opts = [("", "(No cartridges in models/wasm/)")]
            cart_r = (lx + 110.0, ly + 80.0, min(320.0, lw - 126.0), 28.0)
            nb.dropdown(
                "voice_wasm_cart_sel", "", cart_opts,
                value=active_cart.id if active_cart is not None else "",
                rect=cart_r,
            )
        else:
            sc.text(lx + 14, ly + 86, "Model", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            if eng == "finnish_svs":
                model_opts = [("finnish_svs_v2", "finnish_svs_v2 (Human Singing)"), ("finnish_svs_v1", "finnish_svs_v1")]
            elif eng == "guide_synth":
                model_opts = [("guide_synth", "guide_synth (Dry Sine/Saw)")]
            else:
                model_opts = [
                    ("stage5_fi_vocal_xl", "stage5_fi_vocal_xl (Finnish Vocal)"),
                    ("stage2_xl_super", "stage2_xl_super (4B XL Instrument)"),
                    ("stage2_turbo_super", "stage2_turbo_super (2B Fast Sketch)"),
                ]
            if model_ref and not any(k == model_ref for k, _ in model_opts):
                model_opts.insert(0, (model_ref, model_ref))
            mod_r = (lx + 110.0, ly + 80.0, min(320.0, lw - 126.0), 28.0)
            nb.dropdown("voice_model_sel", "", model_opts, value=model_ref or model_opts[0][0], rect=mod_r)

        # 3. Role BELOW Engine/Model (auto-forced & locked whenever Engine/Model makes it obvious!)
        sc.text(lx + 14, ly + 126, "Role", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
        forced_role = forced_role_for_engine(eng, model_ref)
        role_r = (lx + 110.0, ly + 120.0, min(260.0, lw - 126.0), 28.0)
        if forced_role is not None:
            is_voc = forced_role == "vocal"
            sc.rounded_rect(
                *role_r, corner_radius=5,
                fill=C.from_hex(0x1E1B12 if is_voc else 0x0F1D2E),
                border_width=1.0,
                border_color=C.from_hex(0xF59E0B if is_voc else 0x38BDF8),
            )
            lbl_r = "◆ Vocal · forced by engine" if is_voc else "◆ Instrument · forced by engine"
            sc.text(
                role_r[0] + 10.0, ly + 127.0, lbl_r,
                font_size=10.5, mono=True, bold=True,
                color=C.from_hex(0xFBBF24 if is_voc else 0x7DD3FC),
            )
        else:
            nb.segmented_tabs("voice_role_tabs", [("vocal", "Vocal"), ("instrument", "Instrument")], value=role, rect=role_r)

        # Reference Audio Drop Zone (or WASM Gesture & Cartridge Info Panel!)
        ref_y = ly + 168.0
        if eng == "wasm_synth":
            sc.rounded_rect(
                lx + 14, ref_y, lw - 28, 114.0, corner_radius=7,
                fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x22C55E if active_cart else 0x334155),
            )
            if active_cart is not None and active_cart.polyphony_mode == "monophonic":
                sc.text(lx + 24, ref_y + 10, "Neural Gesture Controller · Expressive Performance", font_size=11.0, bold=True, color=C.from_hex(0x38BDF8))
                cur_style = str(dp.get("gesture_style") or active_cart.default_gesture_style)
                style_opts = [(s, s.replace("_", " ").title()) for s in GESTURE_STYLES]
                sc.text(lx + 24, ref_y + 42, "Style", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
                nb.dropdown("voice_wasm_style_sel", "", style_opts, value=cur_style, rect=(lx + 74.0, ref_y + 36.0, 168.0, 26.0))
                pending_v = self._wasm_pending_kwargs.get(voice.id) or {}
                cur_int = float(pending_v.get("intensity", dp.get("intensity", 0.72)))
                cur_exp = float(pending_v.get("expression", dp.get("expression_strength", 1.0)))
                sl_w = max(120.0, (lw - 64.0) * 0.46)
                nb.slider("voice_wasm_intensity", "Intensity", 0.0, 1.0, value=cur_int, rect=(lx + 24.0, ref_y + 70.0, sl_w, 34.0))
                ex_x = lx + 36.0 + sl_w
                nb.slider("voice_wasm_expr", "Expression", 0.0, 1.5, value=cur_exp, rect=(ex_x, ref_y + 70.0, max(110.0, lw - (ex_x - lx) - 24.0), 34.0))
            elif active_cart is not None:
                n_v = sum(len(rows) for rows in active_cart.polyphony_banks.values())
                sc.text(lx + 24, ref_y + 10, f"WASM Cartridge · {active_cart.name}", font_size=11.0, bold=True, color=C.from_hex(0x22C55E))
                sc.text(
                    lx + 24, ref_y + 36,
                    f"ABI: {active_cart.abi} · {n_v}-Voice Bank · {active_cart.sample_rate // 1000} kHz · {len(active_cart.knobs)} Knobs",
                    font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1),
                )
                if active_cart.drum_map:
                    dm_str = ", ".join(f"{k}:{v}" for k, v in list(sorted(active_cart.drum_map.items()))[:6])
                    sc.text(lx + 24, ref_y + 60, self._trunc(f"GM Kit: {dm_str}", lw - 52.0, 10.0, mono=True), font_size=10.0, mono=True, color=C.from_hex(0xFBBF24))
                sc.text(
                    lx + 24, ref_y + 84,
                    f"SHA: {active_cart.wasm_sha256[:12]} · Drop .sswasm.zip anywhere to import",
                    font_size=10.0, mono=True, color=C.from_hex(0x64748B),
                )
            else:
                sc.text(lx + 24, ref_y + 14, "No WASM cartridges found — drop a .sswasm.zip archive anywhere", font_size=11.0, color=C.from_hex(0x94A3B8))
        else:
            sc.rounded_rect(
                lx + 14, ref_y, lw - 28, 114.0, corner_radius=7,
                fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x38BDF8 if ref_path else 0x334155),
            )
            sc.text(lx + 24, ref_y + 10, "Zero-Shot Timbre Reference Audio (Drop .WAV / .FLAC anywhere)", font_size=11.0, bold=True, color=C.from_hex(0x38BDF8))
            ref_in_r = (lx + 24.0, ref_y + 36.0, lw - 122.0, 28.0)
            nb.text_input("voice_ref_input", "", value=self._voice_ref_buf, placeholder="/path/to/singer_or_instrument.wav", rect=ref_in_r)
            ref_btn_r = (lx + lw - 92.0, ref_y + 36.0, 68.0, 28.0)
            nb.button("btn_voice_ref_apply", "Apply", accent=C.from_hex(0x0284C7), rect=ref_btn_r)
            sc.text(
                lx + 24, ref_y + 78,
                self._trunc(f"Active ref: {Path(ref_path).name}" if ref_path else "Active ref: (none — default timbre)", lw - 240.0, 10.5, mono=True),
                font_size=10.5, mono=True, color=C.from_hex(0x22C55E if ref_path else 0x64748B),
            )
            if ref_path:
                nb.button("btn_audition_voice_ref", "▶ Audition", accent=C.from_hex(0x22C55E), rect=(lx + lw - 196.0, ref_y + 72.0, 82.0, 26.0))
            nb.button("btn_open_voice_designer_ref", "◉ Design", accent=C.from_hex(0xA855F7), rect=(lx + lw - 108.0, ref_y + 72.0, 84.0, 26.0))

        # Chambered Phrase + Ship-Anchored Test Take Summary at bottom of Left Panel
        tp_y = ref_y + 130.0
        sc.rounded_rect(
            lx + 14, tp_y, lw - 28, 72.0, corner_radius=7,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        p_lbl = _display_name(phrase) if phrase is not None else "(no phrase)"
        sc.text(lx + 24, tp_y + 10, f"Chambered Test Phrase: {p_lbl}", font_size=11.5, bold=True, color=C.from_hex(0xE2E8F0))
        if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
            rn = self.controller.graph.get(self.selected_realization_id)
            dur_s = float(rn.payload.get("duration_sec", 0.0))
            rn_lbl = _display_name(rn)
            if len(rn_lbl) > 26:
                rn_lbl = rn_lbl[:25] + "…"
            sc.text(
                lx + 24, tp_y + 39,
                self._trunc(f"◆ Anchored: {rn_lbl} ({dur_s:.1f}s)", max(80.0, lw - 244.0), 10.5, mono=True),
                font_size=10.5, mono=True, color=C.from_hex(0x38BDF8),
            )
            pt_r = (lx + lw - 208.0, tp_y + 32.0, 92.0, 28.0)
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x22C55E), rect=pt_r)
        else:
            sc.text(
                lx + 24, tp_y + 36,
                f"No clip yet for seed={self.seed_value} — click ⚡ Guide or ✦ Render",
                font_size=10.5, mono=True, color=C.from_hex(0x94A3B8),
            )
        ep_r = (lx + lw - 110.0, tp_y + 32.0, 86.0, 28.0)
        nb.button("btn_voice_edit_phrase", "♪ Phrase", accent=C.from_hex(0x475569), rect=ep_r)

        # Right Panel: Dynamic WASM Cartridge Knobs (when `wasm_synth`) OR Live Caption Editor
        rx = lx + lw + 12.0
        rw = max(260.0, vw - rx - 12.0)
        sc.rounded_rect(
            rx, ly, rw, lh, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        if eng == "wasm_synth" and active_cart is not None:
            btn_reset_r = (rx + rw - 58.0, ly + 8.0, 46.0, 24.0)
            btn_live_r = (btn_reset_r[0] - 60.0, ly + 8.0, 56.0, 24.0)
            btn_aud_r = (btn_live_r[0] - 78.0, ly + 8.0, 74.0, 24.0)
            title_max_w = max(48.0, btn_aud_r[0] - (rx + 14.0) - 6.0)
            sc.text(
                rx + 14, ly + 12,
                self._trunc(f"Knobs · {active_cart.id}", title_max_w, 12.0, bold=True),
                font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC),
            )
            nb.button("btn_wasm_audition", "♪ Audition", accent=C.from_hex(0x0284C7), rect=btn_aud_r)
            nb.button(
                "btn_wasm_live_toggle",
                "⚡ Live" if self.wasm_live_auto_recompute else "○ Live",
                accent=C.from_hex(0x10B981 if self.wasm_live_auto_recompute else 0x475569),
                rect=btn_live_r,
            )
            nb.button("btn_wasm_reset_knobs", "Reset", accent=C.from_hex(0x475569), rect=btn_reset_r)
            sc.text(
                rx + 14, ly + 32,
                f"Author: {active_cart.author} · v{active_cart.version} · Sandboxed V8 WASM",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            cur_knobs = dict(dp.get("knobs") or {})
            pending_v = self._wasm_pending_kwargs.get(voice.id) or {}
            ky = ly + 56.0
            if not active_cart.knobs:
                sc.text(rx + 14, ky + 6, "This cartridge declares no user knobs.", font_size=11.0, color=C.from_hex(0x94A3B8))
            for kidx, kdef in enumerate(active_cart.knobs[:8]):
                kval = float(pending_v.get(f"knob.{kdef.id}", cur_knobs.get(kdef.id, kdef.default)))
                nb.slider(
                    f"voice_wasm_knob_{kidx}",
                    self._trunc(kdef.label, rw - 92.0, 11.0),
                    float(kdef.min_val),
                    float(kdef.max_val),
                    value=kval,
                    rect=(rx + 14.0, ky, rw - 28.0, 36.0),
                )
                ky += 44.0
            if active_cart.gesture_bindings:
                ky += 6.0
                sc.text(rx + 14, ky, "Bound Gesture Channels:", font_size=10.5, bold=True, color=C.from_hex(0x94A3B8))
                ky += 16.0
                for b in active_cart.gesture_bindings[:7]:
                    tag = " (opt)" if b.optional else ""
                    sc.text(
                        rx + 18, ky,
                        self._trunc(f"slot {b.slot} <- {b.source}{tag}", rw - 32.0, 9.8, mono=True),
                        font_size=9.8, mono=True, color=C.from_hex(0x64748B if b.optional else 0x7DD3FC),
                    )
                    ky += 14.0
        else:
            cap_nid = voice.payload.get("caption_node_id")
            cap_target = str(cap_nid) if (cap_nid and str(cap_nid) in self.controller.graph) else voice.id
            sc.text(rx + 14, ly + 12, "Timbre / Performance Caption", font_size=12.5, bold=True, color=C.from_hex(0xF8FAFC))
            # BUG-022 fix: cover BOTH header AND caption TextArea so right-click works anywhere inside the box!
            sc.hit_region(f"node:{cap_target}", rx, ly, rw, lh, capture_drag=False)
            sc.text(
                rx + 14, ly + 32,
                f"Node: {cap_nid} (right-click header for DAG menu)" if cap_nid else "Inline voice caption",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
            )
            cap_r = (rx + 12.0, ly + 52.0, rw - 24.0, max(160.0, lh - 120.0))
            nb.text_area(
                "voice_caption_area",
                "",
                value=self._voice_caption_text(voice),
                placeholder="Describe timbre, mic placement, and style...",
                rect=cap_r,
            )

    def _render_realization_editor(self, ctx: Any, vw: float, vh: float, real: Node) -> None:
        """Kind Editor for `realization` (Take) nodes (`SPEC-016` §2)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        px, py, pw, ph = cx, 84.0, cw, vh - 128.0
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        q_st = self.render_node_status(real.id)
        q_pos = self.render_queue_position(real.id)
        is_pending = bool(real.payload.get("pending"))
        stale = g.is_stale(real.id)
        dur_s = float(real.payload.get("duration_sec", 0.0))
        sr = int(real.payload.get("sample_rate", 48000))
        eng = str(real.payload.get("metrics", {}).get("engine_id") or "?")
        model = str(real.payload.get("metrics", {}).get("model_ref") or "—")
        if q_st == "rendering":
            st_lbl, st_col = "◌ RENDERING...", 0xC084FC
        elif q_st == "queued":
            st_lbl, st_col = f"↻ QUEUED (#{q_pos})", 0x38BDF8
        elif is_pending:
            st_lbl, st_col = "○ EMPTY (PENDING)", 0x94A3B8
        elif stale:
            st_lbl, st_col = "STALE", 0xF59E0B
        else:
            st_lbl, st_col = "FRESH", 0x22C55E
        sc.text(px + 18, py + 16, f"Take Inspector · {_display_name(real)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {real.id} · Engine: {eng} ({model}) · {dur_s:.2f}s @ {sr} Hz · {st_lbl}",
            font_size=11.5, mono=True, color=C.from_hex(st_col),
        )
        by = py + 78.0
        bx = px + 18.0
        for wid, lbl, acc, bw in [
            ("btn_play_take", "■ Stop" if self.is_playing else "▶ Play Take", 0xEF4444 if self.is_playing else 0x22C55E, 116.0),
            ("btn_insp_recompute", "↻ Recompute", 0x0EA5E9, 118.0),
            ("btn_insp_ctx_menu", "⋮ Node Menu", 0x818CF8, 114.0),
            ("btn_insp_delete", "× Delete Take", 0xEF4444, 118.0),
        ]:
            r = (bx, by, bw, 30.0)
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            bx += bw + 10.0

        # Clickable Provenance Inputs Card
        sc.text(px + 18, py + 132, "Derivation Recipe Inputs (click to edit · right-click for DAG menu):", font_size=12.0, bold=True, color=C.from_hex(0xCBD5E1))
        cy = py + 162.0
        if real.origin is not None and hasattr(real.origin, "inputs"):
            for slot, ids in sorted(real.origin.inputs.items()):
                for uid in ids:
                    if uid not in g:
                        continue
                    un = g.get(uid)
                    row_r = (px + 18.0, cy, min(520.0, pw - 36.0), 30.0)
                    sc.rounded_rect(*row_r, corner_radius=6, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                    sc.text(px + 28, cy + 8, f"{slot:<10} ->  {_display_name(un)} ({un.kind} · {un.id})", font_size=11.0, mono=True, color=C.from_hex(0xE2E8F0))
                    sc.hit_region(f"crumb:{un.id}", *row_r, capture_drag=False, cursor="pointer")
                    cy += 38.0

    def _render_value_editor(self, ctx: Any, vw: float, vh: float, node: Node) -> None:
        """Kind Editor for `decimal` and `text` nodes (`SPEC-016` §2)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        px, py, pw, ph = cx, 84.0, cw, vh - 128.0
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        cur_val = str(node.payload.get("value", ""))
        if self._val_edit_node_id != node.id:
            self._val_edit_node_id = node.id
            self._val_edit_buf = cur_val

        tags = g.tags_for_node(node.id)
        tag_s = f" · #{', #'.join(tags)}" if tags else ""
        sc.text(px + 18, py + 16, f"{node.kind.title()} Editor · {_display_name(node)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {node.id}{tag_s} · {'MUTABLE' if node.is_editable else 'DERIVED (immutable)'}",
            font_size=11.5, mono=True, color=C.from_hex(0x22C55E if node.is_editable else 0xF59E0B),
        )

        y = py + 80.0
        if node.is_editable:
            in_h = 28.0 if node.kind == "decimal" else 110.0
            in_r = (px + 18.0, y, min(420.0, pw - 130.0), in_h)
            if node.kind == "decimal":
                nb.text_input("val_editor_input", "", value=self._val_edit_buf, placeholder="Value...", rect=in_r)
            else:
                nb.text_area("val_editor_input", "", value=self._val_edit_buf, placeholder="Text value...", rect=in_r)
            sc.hit_region(f"node:{node.id}", *in_r, capture_drag=False)
            ap_r = (px + min(420.0, pw - 130.0) + 28.0, y, 86.0, 28.0)
            nb.button("btn_val_apply", "Apply", accent=C.from_hex(0x22C55E), rect=ap_r)
            y += in_h + 18.0
        else:
            cmd_txt = node.origin.command if (node.origin is not None and hasattr(node.origin, "command")) else "derived"
            params_txt = str(getattr(node.origin, "params", {}))
            sc.rounded_rect(px + 18, y, min(580.0, pw - 36), 62, corner_radius=6, fill=C.from_hex(0x1E1B12), border_width=1.0, border_color=C.from_hex(0xF59E0B))
            sc.text(px + 28, y + 10, f"Current value: {cur_val}", font_size=12.5, mono=True, bold=True, color=C.from_hex(0xFBBF24))
            sc.text(px + 28, y + 34, f"Formula: {cmd_txt} {params_txt}", font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1))
            y += 74.0
            for idx, (wid, lbl, acc) in enumerate([
                ("btn_insp_thaw", "Thaw Editable Copy", 0xF59E0B),
                ("btn_insp_recompute", "↻ Recompute", 0x0EA5E9),
            ]):
                r = (px + 18.0 + idx * 158.0, y, 148.0, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            y += 42.0

        if node.kind == "decimal":
            sc.text(px + 18, y, "Live Derivations (Derive & Replace in place):", font_size=11.5, bold=True, color=C.from_hex(0xCBD5E1))
            y += 24.0
            for idx, (wid, lbl, acc) in enumerate([
                ("btn_val_half", "× 0.5 & Replace", 0xF59E0B),
                ("btn_val_double", "× 2 & Replace", 0xF59E0B),
                ("btn_val_plus10", "+ 10 & Replace", 0x38BDF8),
                ("btn_val_minus10", "- 10 & Replace", 0x38BDF8),
            ]):
                r = (px + 18.0 + idx * 140.0, y, 130.0, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
            y += 44.0

        # Clickable upstream & downstream links
        rel_ids = list(g.upstream(node.id, recursive=False, include_structural=True)) + list(g.downstream(node.id, recursive=False))
        if rel_ids:
            sc.text(px + 18, y, "Connected DAG Nodes (click to focus):", font_size=11.5, bold=True, color=C.from_hex(0x94A3B8))
            y += 24.0
            for rid in rel_ids[:5]:
                if rid not in g:
                    continue
                rn = g.get(rid)
                rr = (px + 18.0, y, min(480.0, pw - 36.0), 28.0)
                sc.rounded_rect(*rr, corner_radius=5, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                sc.text(px + 28, y + 7, f"{_display_name(rn)} ({rn.kind} · {rn.id})", font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0))
                sc.hit_region(f"crumb:{rn.id}", *rr, capture_drag=False, cursor="pointer")
                y += 34.0

    # --- Interactive GPU `curve` Kind Editor (`SPEC-028`) ---

    @staticmethod
    def _curve_domain(node: Node) -> tuple[float, float, float]:
        """Return `(max_beat, v_min, v_max)` for displaying/editing a `curve` node."""
        pts = list(node.payload.get("points") or ())
        unit = str(node.payload.get("unit") or "").strip().lower()
        max_b = max(4.0, max((float(pt.get("beat", 0.0)) for pt in pts), default=4.0))
        if unit == "db":
            v_min, v_max = -24.0, 6.0
        elif unit == "pan":
            v_min, v_max = -1.0, 1.0
        elif unit in ("norm", "prob", "ratio"):
            v_min, v_max = 0.0, 1.0
        else:
            vals = [float(pt.get("value", 0.0)) for pt in pts] or [0.0, 1.0]
            v_min, v_max = min(vals) - 1.0, max(vals) + 1.0
        for pt in pts:
            v = float(pt.get("value", 0.0))
            if v < v_min:
                v_min = math.floor(v - 1.0)
            if v > v_max:
                v_max = math.ceil(v + 1.0)
        if v_max <= v_min + 1e-4:
            v_max = v_min + 1.0
        return max_b, v_min, v_max

    def _curve_local_to_bv(self, node: Node, lx: float, ly: float) -> tuple[float, float]:
        _cx, _cy, cw, ch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 26.0
        plot_w = max(40.0, cw - pad_l - pad_r)
        plot_h = max(40.0, ch - pad_t - pad_b)
        max_b, v_min, v_max = self._curve_domain(node)
        fx = max(0.0, min(1.0, (lx - pad_l) / plot_w))
        fy = max(0.0, min(1.0, 1.0 - (ly - pad_t) / plot_h))
        beat = round((fx * max_b) * 4.0) / 4.0
        raw_v = v_min + fy * (v_max - v_min)
        step_v = 0.5 if (v_max - v_min) > 4.0 else 0.05
        val = round(raw_v / step_v) * step_v
        return max(0.0, beat), round(val, 3)

    def _curve_bv_to_local(self, node: Node, beat: float, value: float) -> tuple[float, float]:
        _cx, _cy, cw, ch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 26.0
        plot_w = max(40.0, cw - pad_l - pad_r)
        plot_h = max(40.0, ch - pad_t - pad_b)
        max_b, v_min, v_max = self._curve_domain(node)
        x = pad_l + (max(0.0, min(max_b, beat)) / max(0.01, max_b)) * plot_w
        y = pad_t + (1.0 - (value - v_min) / max(1e-4, v_max - v_min)) * plot_h
        return x, y

    def _handle_curve_pointer_down(self, ctx: Any, lx: float, ly: float, btn: str) -> None:
        focal = self._focal_node()
        if focal is None or focal.kind != "curve" or not focal.is_editable:
            return
        pts = list(focal.payload.get("points") or ())
        hit_idx: int | None = None
        best_d = 12.0
        for i, pt in enumerate(pts):
            px_i, py_i = self._curve_bv_to_local(focal, float(pt.get("beat", 0.0)), float(pt.get("value", 0.0)))
            d = math.hypot(lx - px_i, ly - py_i)
            if d <= best_d:
                best_d = d
                hit_idx = i

        if btn == "right":
            if hit_idx is not None:
                res = self.run_command(format_command("curve.delete_point", focal.id, idx=hit_idx), ctx=ctx)
                if res.ok:
                    self._curve_selected_pt = max(0, hit_idx - 1) if len(pts) > 1 else None
            return

        if btn != "left":
            return

        if hit_idx is not None:
            self._curve_selected_pt = hit_idx
            pt = pts[hit_idx]
            self._curve_drag = {
                "curve_id": focal.id,
                "idx": hit_idx,
                "last_b": float(pt.get("beat", 0.0)),
                "last_v": float(pt.get("value", 0.0)),
            }
            return

        # Left-click empty grid: add breakpoint!
        beat, val = self._curve_local_to_bv(focal, lx, ly)
        res = self.run_command(format_command("curve.add_point", focal.id, beat=beat, value=val), ctx=ctx, toast=False)
        if res.ok:
            new_idx = int(res.data.get("index", len(pts)))
            self._curve_selected_pt = new_idx
            self._curve_drag = {"curve_id": focal.id, "idx": new_idx, "last_b": beat, "last_v": val}

    def _handle_curve_pointer_move(self, ctx: Any, lx: float, ly: float) -> None:
        if not self._curve_drag:
            return
        cid = str(self._curve_drag["curve_id"])
        if cid not in self.controller.graph:
            return
        cn = self.controller.graph.get(cid)
        if cn.kind != "curve" or not cn.is_editable:
            return
        beat, val = self._curve_local_to_bv(cn, lx, ly)
        if abs(beat - float(self._curve_drag["last_b"])) > 1e-4 or abs(val - float(self._curve_drag["last_v"])) > 1e-4:
            idx = int(self._curve_drag["idx"])
            res = self.run_command(format_command("curve.move_point", cid, idx=idx, beat=beat, value=val), ctx=ctx, toast=False)
            if res.ok:
                new_idx = int(res.data.get("index", idx))
                self._curve_drag["idx"] = new_idx
                self._curve_drag["last_b"] = beat
                self._curve_drag["last_v"] = val
                self._curve_selected_pt = new_idx

    def _render_curve_editor(self, ctx: Any, vw: float, vh: float, node: Node) -> None:
        """Interactive GPU Breakpoint Curve Editor (`SPEC-028`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        cx, cw = self._content_bounds(vw)

        # Toolbar: Name + 6 1-click Presets + Point Interp / Del + Back to Track
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        nb.button("btn_cv_back_track", "← Track", accent=C.from_hex(0x334155), rect=(cx + 6.0, 87.0, 66.0, 28.0))
        nb.text_input("curve_rename", "", value=_display_name(node), placeholder="Curve name...", rect=(cx + 78.0, 87.0, 148.0, 28.0))
        bx = cx + 232.0
        short_lbls = {"fade_in": "Fade In", "fade_out": "Fade Out", "boost": "Boost", "duck": "Duck", "pan_lr": "Pan L→R", "pan_rl": "Pan R→L"}
        for pkey, pspec in AUTOMATION_PRESETS.items():
            pw_b = 68.0 if cw >= 980.0 else 58.0
            if bx + pw_b < vw - 170.0:
                nb.button(f"btn_cv_pre_{pkey}", short_lbls.get(pkey, str(pspec["label"])), accent=C.from_hex(0x4F46E5), rect=(bx, 87.0, pw_b, 28.0))
                bx += pw_b + 4.0

        pts = list(node.payload.get("points") or ())
        sel_pt = pts[self._curve_selected_pt] if (self._curve_selected_pt is not None and 0 <= self._curve_selected_pt < len(pts)) else None
        cur_interp = str(sel_pt.get("interp", "linear")).upper() if sel_pt is not None else "LIN"
        nb.button("btn_cv_tog_interp", f"Mode: {cur_interp}", accent=C.from_hex(0x0284C7), rect=(vw - 166.0, 87.0, 84.0, 28.0))
        nb.button("btn_cv_del_pt", "× Del Pt", accent=C.from_hex(0xDC2626 if len(pts) > 1 else 0x334155), rect=(vw - 78.0, 87.0, 66.0, 28.0))

        # Main Breakpoint Canvas Card
        gx, gy, gw = cx, 124.0, cw
        gh = max(240.0, vh - gy - 62.0)
        self._curve_rect = (gx, gy + 28.0, gw, gh - 28.0)
        sc.rounded_rect(gx, gy, gw, gh, corner_radius=8, fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155))
        sc.rounded_rect(gx, gy, gw, 28.0, corner_radius=0, fill=C.from_hex(0x111827))
        unit = str(node.payload.get("unit") or "norm")
        sel_txt = (
            f" · Selected #{self._curve_selected_pt}: beat={float(sel_pt['beat']):g}, val={float(sel_pt['value']):g} {unit} ({cur_interp})"
            if sel_pt is not None
            else ""
        )
        sc.text(
            gx + 12.0, gy + 7.0,
            f"Curve Editor · {_display_name(node)} ({len(pts)} pts · {unit}){sel_txt} · Click=Add · Drag=Move · Right-Click=Delete",
            font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0), max_width=gw - 24.0,
        )

        # Plot grid & axes
        ccx, ccy, ccw, cch = self._curve_rect
        pad_l, pad_r, pad_t, pad_b = 54.0, 20.0, 18.0, 26.0
        plot_x = ccx + pad_l
        plot_y = ccy + pad_t
        plot_w = max(40.0, ccw - pad_l - pad_r)
        plot_h = max(40.0, cch - pad_t - pad_b)
        max_b, v_min, v_max = self._curve_domain(node)

        sc.rounded_rect(plot_x, plot_y, plot_w, plot_h, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))

        # Horizontal value gridlines
        n_rows = 6
        for ri in range(n_rows + 1):
            frac = ri / float(n_rows)
            val = v_max - frac * (v_max - v_min)
            yy = plot_y + frac * plot_h
            is_zero = abs(val) < 0.05
            sc.rounded_rect(plot_x, yy, plot_w, 1.4 if is_zero else 1.0, fill=C.from_hex(0x475569 if is_zero else 0x172033))
            sc.text(ccx + 6.0, yy - 5.0, f"{val:+.1f}" if abs(v_max - v_min) <= 4.0 else f"{val:+.0f}", font_size=9.5, mono=True, color=C.from_hex(0xCBD5E1 if is_zero else 0x64748B))

        # Vertical beat gridlines
        n_beats_i = max(1, int(math.ceil(max_b)))
        beat_step_g = 1 if n_beats_i <= 16 else (2 if n_beats_i <= 32 else 4)
        for bi in range(0, n_beats_i + 1, beat_step_g):
            xx = plot_x + (float(bi) / max(0.01, max_b)) * plot_w
            sc.rounded_rect(xx, plot_y, 1.2 if bi % 4 == 0 else 1.0, plot_h, fill=C.from_hex(0x334155 if bi % 4 == 0 else 0x172033))
            sc.text(xx - 4.0, plot_y + plot_h + 6.0, f"{bi}b", font_size=9.0, mono=True, color=C.from_hex(0x64748B))

        # Curve polyline (honoring `linear` & `step`)
        poly: list[tuple[float, float]] = []
        screen_pts: list[tuple[float, float, int]] = []
        for i, pt in enumerate(pts):
            lx_p, ly_p = self._curve_bv_to_local(node, float(pt.get("beat", 0.0)), float(pt.get("value", 0.0)))
            sx_p, sy_p = ccx + lx_p, ccy + ly_p
            if i > 0 and str(pts[i - 1].get("interp", "linear")).lower() == "step":
                poly.append((sx_p, poly[-1][1]))
            poly.append((sx_p, sy_p))
            screen_pts.append((sx_p, sy_p, i))
        if len(poly) >= 2:
            sc.polyline(poly, stroke_width=2.8, color=C.from_hex(0xA855F7))

        # Breakpoint diamond handles
        for sx_p, sy_p, i in screen_pts:
            is_sel = i == self._curve_selected_pt
            is_step = str(pts[i].get("interp", "linear")).lower() == "step"
            r_pt = 7.0 if is_sel else 5.5
            fill_c = 0x38BDF8 if is_sel else (0xF59E0B if is_step else 0xE9D5FF)
            sc.polygon(
                [(sx_p, sy_p - r_pt), (sx_p + r_pt, sy_p), (sx_p, sy_p + r_pt), (sx_p - r_pt, sy_p)],
                fill=C.from_hex(fill_c),
                stroke_width=1.6,
                stroke_color=C.from_hex(0xF8FAFC),
            )
            if is_sel:
                sc.text(
                    sx_p + 10.0, sy_p - 12.0,
                    f"({float(pts[i]['beat']):g}b, {float(pts[i]['value']):g})",
                    font_size=9.5, mono=True, bold=True, color=C.from_hex(0x38BDF8),
                )

        sc.hit_region("curve_canvas", ccx, ccy, ccw, cch, capture_drag=True, cursor="crosshair")

    # --- Phrase Multi-Select & Track Arrangement Helpers (`SPEC-017` + `SPEC-018`) ---

    def _transpose_active_phrase_notes(self, ctx: Any, semitones: int) -> None:
        p = self._active_phrase()
        if p is None or not p.is_editable:
            return
        notes = p.payload.get("notes") or []
        valid = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
        idx_s = ",".join(str(i) for i in valid) if valid else None
        self.run_command(format_command("note.transpose", p.id, semitones=semitones, indices=idx_s), ctx=ctx)

    def _update_marquee_selection(self) -> None:
        m = self._pr_marquee
        phrase = self._active_phrase()
        if m is None or phrase is None:
            return
        x0, x1 = min(m["x0"], m["x1"]), max(m["x0"], m["x1"])
        y0, y1 = min(m["y0"], m["y1"]), max(m["y0"], m["y1"])
        row_h = max(12.0, self._pr_grid_h() / VISIBLE_PITCH_ROWS)
        sel: set[int] = set()
        for idx, nt in enumerate(phrase.payload.get("notes") or ()):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            ny0 = row * row_h
            ny1 = ny0 + row_h
            nx0 = KEY_RAIL_W + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nx1 = nx0 + max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx0 <= x1 and nx1 >= x0 and ny0 <= y1 and ny1 >= y0:
                sel.add(idx)
        self.selected_note_indices = sel

    def _get_clip_peaks(self, sha: str, bins: int = 48) -> list[float]:
        if not sha:
            return []
        cached = self._waveform_cache.get(sha)
        if cached is not None:
            return cached
        if not self.controller.blob_store.has(sha):
            self._waveform_cache[sha] = []
            return []
        try:
            peaks = read_audio_peaks(self.controller.blob_store.path_for(sha), bins=bins)
            self._waveform_cache[sha] = peaks
            return peaks
        except Exception:
            self._waveform_cache[sha] = []
            return []

    def _clip_timing_beats(self, clip: Mapping[str, Any]) -> tuple[float, float, float]:
        """Return `(lead_in_beats, core_beats, tail_beats)` for a Track clip (`SPEC-027`)."""
        g = self.controller.graph
        src_id = str(clip.get("source_node_id") or clip.get("realization_id") or "")
        bpm = self._get_bpm()
        b_per_sec = max(30.0, bpm) / 60.0
        if src_id in g:
            src = g.get(src_id)
            if src.kind == "realization":
                total_s = float(src.payload.get("duration_sec") or src.payload.get("core_duration_sec") or 0.0)
                lead_s = float(src.payload.get("lead_in_sec") or 0.0)
                tail_s = float(src.payload.get("tail_sec") or 0.0)
                trim_s = float(clip.get("trim_start_sec") or 0.0)
                raw_te = clip.get("trim_end_sec")
                if total_s > 0.0:
                    eff_end = float(raw_te) if raw_te is not None else total_s
                    eff_total = max(0.05, eff_end - trim_s)
                    eff_lead = max(0.0, min(eff_total - 0.05, lead_s - trim_s))
                    eff_tail = 0.0 if raw_te is not None else max(0.0, min(tail_s, eff_total - eff_lead - 0.05))
                    core_s = max(0.05, eff_total - eff_lead - eff_tail)
                    return eff_lead * b_per_sec, core_s * b_per_sec, eff_tail * b_per_sec
            elif src.kind == "track":
                bpb = beats_per_bar(str(src.payload.get("time_sig") or "4/4"))
                return 0.0, max(bpb, float(src.payload.get("length_bars", 4.0)) * bpb), 0.0
        return 0.0, 4.0, 0.0

    def _clip_duration_beats(self, clip: Mapping[str, Any]) -> float:
        _lead_b, core_b, tail_b = self._clip_timing_beats(clip)
        return max(0.5, core_b + tail_b)

    def _clip_display_label(self, clip: Mapping[str, Any]) -> str:
        """Resolve live display label for a Track clip (auto-tracks upstream renames with zero staleness)."""
        g = self.controller.graph
        src_id = str(clip.get("source_node_id") or clip.get("realization_id") or "")
        raw_lbl = str(clip.get("label") or "").strip()
        if src_id in g:
            src = g.get(src_id)
            if not raw_lbl or src.is_derived:
                return _display_name(src)
        return raw_lbl or src_id

    def _tr_total_beats(self, track: Node | None = None) -> float:
        tr = track if track is not None else self._active_track()
        bars = float(tr.payload.get("length_bars", 8.0)) if tr is not None else 8.0
        base_ts = str(tr.payload.get("time_sig") or "4/4") if tr is not None else "4/4"
        mcs = (tr.payload.get("meter_changes") or ()) if tr is not None else ()
        total = max(12.0, track_total_beats_from_grid(bars, base_ts, mcs))
        if tr is not None:
            last_bpb = beats_per_bar(mcs[-1]["time_sig"]) if mcs else beats_per_bar(base_ts)
            for cl in tr.payload.get("clips") or ():
                end_b = float(cl.get("start_beat", 0.0)) + self._clip_duration_beats(cl)
                if end_b > total:
                    extra_bars = math.ceil((end_b - total) / max(0.5, last_bpb))
                    total += extra_bars * last_bpb
        return total

    def _tr_grid_h(self) -> float:
        _tx, _ty, _tw, th = self._tr_rect
        return max(60.0, th - TR_HEADER_H - TR_RULER_H - TR_HSCROLL_H)

    def _tr_lane_h(self, track: Node) -> float:
        grid_h = self._tr_grid_h()
        n_lanes = max(1, len(track.payload.get("lanes") or []))
        return max(54.0, min(96.0, grid_h / n_lanes))

    def _tr_lane_mute_solo(self, track: Node, lane_obj: Mapping[str, Any]) -> tuple[bool, bool]:
        """Return effective `(mute, solo)` for a Track lane (honoring derived-Track UI audition overrides)."""
        lid = str(lane_obj.get("lane_id") or "")
        if not track.is_editable:
            ov = self._tr_derived_lane_ms.get(track.id) or {}
            if lid in ov:
                return bool(ov[lid][0]), bool(ov[lid][1])
        return bool(lane_obj.get("mute", False)), bool(lane_obj.get("solo", False))

    def _tr_max_scroll_y(self, track: Node | None = None) -> float:
        tr = track if track is not None else self._active_track()
        if tr is None:
            return 0.0
        n_lanes = max(1, len(tr.payload.get("lanes") or []))
        return max(0.0, n_lanes * self._tr_lane_h(tr) - self._tr_grid_h())

    def _set_tr_scroll_y(self, val: float, track: Node | None = None) -> None:
        max_y = self._tr_max_scroll_y(track)
        self.tr_scroll_y = max(0.0, min(max_y, float(val)))

    def _tr_vscroll_from_local_y(self, ly: float) -> None:
        tr = self._active_track()
        grid_h = self._tr_grid_h()
        max_y = self._tr_max_scroll_y(tr)
        if max_y <= 1e-6 or tr is None:
            self.tr_scroll_y = 0.0
            return
        total_h = max(grid_h, max(1, len(tr.payload.get("lanes") or [])) * self._tr_lane_h(tr))
        thumb_h = max(24.0, (grid_h - 4.0) * min(1.0, grid_h / max(1.0, total_h)))
        max_travel = max(1.0, (grid_h - 4.0) - thumb_h)
        ratio = max(0.0, min(1.0, (ly - 2.0 - thumb_h * 0.5) / max_travel))
        self.tr_scroll_y = ratio * max_y

    def _tr_visible_beats(self, track: Node | None = None) -> float:
        _tx, _ty, tw, _th = self._tr_rect
        vscroll_w = TR_VSCROLL_W if self._tr_max_scroll_y(track) > 1e-6 else 0.0
        return max(40.0, tw - TR_LANE_W - vscroll_w) / max(10.0, self.tr_px_per_beat)

    def _set_tr_left_beat(self, val: float, track: Node | None = None) -> None:
        max_left = max(0.0, self._tr_total_beats(track) - self._tr_visible_beats(track))
        self.tr_left_beat = max(0.0, min(max_left, float(val)))

    def _tr_hscroll_from_local_x(self, lx: float) -> None:
        _tx, _ty, tw, _th = self._tr_rect
        tr = self._active_track()
        vscroll_w = TR_VSCROLL_W if self._tr_max_scroll_y(tr) > 1e-6 else 0.0
        grid_w = max(40.0, tw - TR_LANE_W - vscroll_w)
        total_b = self._tr_total_beats(tr)
        vis_b = self._tr_visible_beats(tr)
        max_left = max(0.0, total_b - vis_b)
        if max_left <= 1e-6:
            self.tr_left_beat = 0.0
            return
        thumb_w = max(28.0, (grid_w - 4.0) * min(1.0, vis_b / max(0.01, total_b)))
        max_travel = max(1.0, (grid_w - 4.0) - thumb_w)
        ratio = max(0.0, min(1.0, (lx - 2.0 - thumb_w * 0.5) / max_travel))
        self.tr_left_beat = ratio * max_left

    def _track_collect_selected_payload(self, tr: Node) -> tuple[dict[str, Any] | None, float]:
        """Serialize currently selected clips & automations relative to earliest `start_beat`; return `(payload, max_end_beat)`."""
        g = self.controller.graph
        sel_clips = [dict(cl) for cl in (tr.payload.get("clips") or ()) if str(cl.get("clip_id")) in self._tr_selected_clip_ids]
        sel_autos = [dict(au) for au in (tr.payload.get("automations") or ()) if str(au.get("auto_id")) in self._tr_selected_auto_ids]
        if not sel_clips and not sel_autos:
            return None, 0.0
        min_b = min(
            [float(cl.get("start_beat", 0.0)) for cl in sel_clips]
            + [float(au.get("start_beat", 0.0)) for au in sel_autos]
        )
        max_e = max(
            [float(cl.get("start_beat", 0.0)) + self._clip_duration_beats(cl) for cl in sel_clips]
            + [float(au.get("start_beat", 0.0)) + float(au.get("duration_beats", 4.0)) for au in sel_autos]
        )
        clip_entries = [
            {
                "source_node_id": str(cl.get("source_node_id") or cl.get("realization_id") or ""),
                "lane_id": str(cl.get("lane_id") or ""),
                "rel_beat": round(float(cl.get("start_beat", 0.0)) - min_b, 4),
                "channel": str(cl.get("channel") or ""),
                "gain_db": float(cl.get("gain_db", 0.0)),
                "trim_start_sec": float(cl.get("trim_start_sec", 0.0)),
                **({"trim_end_sec": float(cl["trim_end_sec"])} if cl.get("trim_end_sec") is not None else {}),
                "label": str(cl.get("label") or ""),
            }
            for cl in sel_clips
        ]
        auto_entries: list[dict[str, Any]] = []
        for au in sel_autos:
            cnid = str(au.get("curve_node_id") or "")
            pts = list(g.get(cnid).payload.get("points") or ()) if (cnid in g and g.get(cnid).kind == "curve") else []
            unit = str(g.get(cnid).payload.get("unit") or "") if (cnid in g and g.get(cnid).kind == "curve") else ""
            auto_entries.append(
                {
                    "lane_id": str(au.get("lane_id") or ""),
                    "rel_beat": round(float(au.get("start_beat", 0.0)) - min_b, 4),
                    "channel": str(au.get("channel") or "master"),
                    "param": str(au.get("param") or "gain_db"),
                    "duration_beats": float(au.get("duration_beats", 4.0)),
                    "label": str(au.get("label") or ""),
                    "points": [{"beat": float(pt.get("beat", 0.0)), "value": float(pt.get("value", 0.0)), "interp": str(pt.get("interp", "linear"))} for pt in pts],
                    "unit": unit,
                }
            )
        return {"clips": clip_entries, "autos": auto_entries}, max_e

    def _track_copy_selected(self, ctx: Any) -> None:
        tr = self._active_track()
        if tr is None:
            return
        payload, _ = self._track_collect_selected_payload(tr)
        if not payload:
            return
        self._tr_clipboard = payload
        cnt = len(payload["clips"]) + len(payload["autos"])
        try:
            ctx.toast(f"Copied {cnt} track item(s)")
        except Exception:
            pass

    @staticmethod
    def _non_overlapping_paste_offset(tr: Node, payload: Mapping[str, Any], start_offset: float) -> float:
        """Advance `start_offset` if any pasted automation would overlap an existing same-(channel,param) automation."""
        autos_in = list(payload.get("autos") or ())
        existing = list(tr.payload.get("automations") or ())
        if not autos_in or not existing:
            return start_offset
        off = float(start_offset)
        for _ in range(32):
            bumped = False
            for pa in autos_in:
                ch = str(pa.get("channel") or "master").strip().lower()
                pm = str(pa.get("param") or "gain_db").strip().lower()
                s0 = off + float(pa.get("rel_beat", 0.0))
                s1 = s0 + float(pa.get("duration_beats", 4.0))
                for ex in existing:
                    if str(ex.get("channel") or "").strip().lower() != ch or str(ex.get("param") or "").strip().lower() != pm:
                        continue
                    e0 = float(ex.get("start_beat", 0.0))
                    e1 = e0 + float(ex.get("duration_beats", 4.0))
                    if s0 < e1 - 1e-6 and s1 > e0 + 1e-6:
                        off = math.ceil(e1 - float(pa.get("rel_beat", 0.0)))
                        bumped = True
                        break
                if bumped:
                    break
            if not bumped:
                break
        return max(0.0, off)

    def _track_paste_clipboard(self, ctx: Any, *, offset_beat: float | None = None) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable or not self._tr_clipboard:
            return
        if offset_beat is None:
            _p, sel_end = self._track_collect_selected_payload(tr)
            if sel_end > 0.0:
                offset_beat = math.ceil(sel_end)
            else:
                all_ends = [float(cl.get("start_beat", 0.0)) + self._clip_duration_beats(cl) for cl in (tr.payload.get("clips") or ())]
                all_ends += [float(au.get("start_beat", 0.0)) + float(au.get("duration_beats", 4.0)) for au in (tr.payload.get("automations") or ())]
                offset_beat = math.ceil(max(all_ends)) if all_ends else 0.0
        offset_beat = self._non_overlapping_paste_offset(tr, self._tr_clipboard, float(offset_beat))
        res = self.run_command(
            format_command("track.paste_items", tr.id, items_json=json.dumps(self._tr_clipboard), offset_beat=offset_beat),
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_clip_ids = set(str(x) for x in (res.data.get("clip_ids") or ()))
            self._tr_selected_auto_ids = set(str(x) for x in (res.data.get("auto_ids") or ()))

    def _track_duplicate_selected(self, ctx: Any) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable:
            return
        payload, max_e = self._track_collect_selected_payload(tr)
        if not payload:
            return
        safe_off = self._non_overlapping_paste_offset(tr, payload, max_e)
        res = self.run_command(
            format_command("track.paste_items", tr.id, items_json=json.dumps(payload), offset_beat=safe_off),
            ctx=ctx,
        )
        if res.ok:
            self._tr_selected_clip_ids = set(str(x) for x in (res.data.get("clip_ids") or ()))
            self._tr_selected_auto_ids = set(str(x) for x in (res.data.get("auto_ids") or ()))

    def _update_track_marquee_selection(self) -> None:
        m = self._tr_marquee
        tr = self._active_track()
        if m is None or tr is None:
            return
        lanes = list(tr.payload.get("lanes") or [])
        if not lanes:
            return
        lane_h = self._tr_lane_h(tr)
        x0, x1 = min(m["x0"], m["x1"]), max(m["x0"], m["x1"])
        y0, y1 = min(m["y0"], m["y1"]), max(m["y0"], m["y1"])
        b0 = self.tr_left_beat + (x0 - TR_LANE_W) / max(10.0, self.tr_px_per_beat)
        b1 = self.tr_left_beat + (x1 - TR_LANE_W) / max(10.0, self.tr_px_per_beat)
        lane_idx_map = {str(ln["lane_id"]): i for i, ln in enumerate(lanes)}
        sel_c: set[str] = set()
        sel_a: set[str] = set()
        for cl in tr.payload.get("clips") or ():
            li = lane_idx_map.get(str(cl.get("lane_id")), -1)
            if li < 0:
                continue
            ly0 = li * lane_h - self.tr_scroll_y
            ly1 = ly0 + lane_h
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            if (sb + core_b + tail_b) >= b0 and (sb - lead_b) <= b1 and ly1 >= y0 and ly0 <= y1:
                sel_c.add(str(cl["clip_id"]))
        for au in tr.payload.get("automations") or ():
            li = lane_idx_map.get(str(au.get("lane_id")), -1)
            if li < 0:
                continue
            ly0 = li * lane_h - self.tr_scroll_y
            ly1 = ly0 + lane_h
            sb = float(au.get("start_beat", 0.0))
            db = float(au.get("duration_beats", 4.0))
            if (sb + db) >= b0 and sb <= b1 and ly1 >= y0 and ly0 <= y1:
                sel_a.add(str(au["auto_id"]))
        self._tr_selected_clip_ids = sel_c
        self._tr_selected_auto_ids = sel_a

    def _handle_track_ruler_pointer_down(
        self, ctx: Any, lx: float, _ly: float, btn: str, *, shift_held: bool = False
    ) -> None:
        """Click/drag/right-click on the Track Timeline Ruler (`WRK-047` + `WRK-049`):
        - Left-drag: set Loop Selection range `[start_beat, end_beat)` (bar-snapped, Shift = 1-beat snap)
        - Left-click on Marker pill: open inline Marker Editor
        - Left-click on empty ruler: seek playhead
        - Right-click: add/remove Section Marker
        """
        tr = self._active_track()
        if tr is None:
            return
        px_per_b = max(10.0, self.tr_px_per_beat)
        beat = max(0.0, min(self._tr_total_beats(tr), self.tr_left_beat + lx / px_per_b))
        markers = list(tr.payload.get("markers") or [])

        def _hit_marker() -> dict[str, Any] | None:
            for mk in reversed(markers):
                mb = float(mk.get("beat", 0.0))
                mx = (mb - self.tr_left_beat) * px_per_b
                mlbl = f"▶ {str(mk.get('label', 'Sec'))}"
                pill_w = max(34.0, min(110.0, len(mlbl) * 5.8 + 8.0))
                if mx - 4.0 <= lx <= mx + pill_w + 4.0:
                    return mk
            return None

        hit_mk = _hit_marker()
        if btn == "right":
            if not tr.is_editable:
                ctx.toast("Thaw derived track to edit markers")
                return
            if hit_mk is not None:
                hb = round(float(hit_mk.get("beat", 0.0)), 4)
                self.run_command(format_command("track.remove_marker", tr.id, beat=hb), ctx=ctx)
                if self._tr_selected_marker_beat is not None and abs(self._tr_selected_marker_beat - hb) <= 0.05:
                    self._tr_selected_marker_beat = None
            else:
                bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4"))
                snap_b = round(round(beat / max(1.0, bpb)) * max(1.0, bpb), 4)
                used_lbls = {str(m.get("label", "")) for m in markers}
                presets = ("Intro", "Verse", "Chorus", "Solo", "Bridge", "Outro")
                lbl = next((p for p in presets if p not in used_lbls), f"Section {len(markers) + 1}")
                res = self.run_command(format_command("track.add_marker", tr.id, beat=snap_b, label=lbl), ctx=ctx)
                if res.ok:
                    self._tr_selected_marker_beat = snap_b
                    self._render_studio(ctx)
            return
        if btn == "left":
            if hit_mk is not None and tr.is_editable and not shift_held:
                self._tr_selected_marker_beat = round(float(hit_mk.get("beat", 0.0)), 4)
                self._render_studio(ctx)
                return
            self._tr_ruler_drag = {
                "anchor_lx": lx,
                "anchor_beat": beat,
                "moved": False,
                "shift": shift_held,
            }

    def _handle_track_ruler_pointer_move(self, ctx: Any, lx: float) -> None:
        tr = self._active_track()
        rd = self._tr_ruler_drag
        if tr is None or rd is None:
            return
        if not rd.get("moved") and abs(lx - float(rd["anchor_lx"])) < 6.0:
            return
        rd["moved"] = True
        px_per_b = max(10.0, self.tr_px_per_beat)
        total_b = self._tr_total_beats(tr)
        cur_b = max(0.0, min(total_b, self.tr_left_beat + lx / px_per_b))
        anc_b = float(rd["anchor_beat"])
        bpb = beats_per_bar(str(tr.payload.get("time_sig") or "4/4"))
        step = 1.0 if rd.get("shift") else max(1.0, bpb)
        lo_raw, hi_raw = min(anc_b, cur_b), max(anc_b, cur_b)
        s0 = max(0.0, math.floor(lo_raw / step) * step)
        e0 = min(total_b, math.ceil(max(hi_raw, s0 + step * 0.5) / step) * step)
        if e0 <= s0 + 0.25:
            e0 = min(total_b, s0 + step)
        if e0 > s0 + 0.25:
            self._tr_loop_range = (round(s0, 4), round(e0, 4))
            self._tr_loop_enabled = True
            self._apply_track_loop_to_audio(seek_if_outside=False)
            self._render_studio(ctx)

    def _handle_track_pointer_down(
        self, ctx: Any, lx: float, ly: float, btn: str, sx: float, sy: float, *, shift_held: bool = False
    ) -> None:
        self._tr_selected_marker_beat = None
        tr = self._active_track()
        if tr is None:
            return
        lanes = list(tr.payload.get("lanes") or [])
        if not lanes:
            return
        lane_h = self._tr_lane_h(tr)
        lane_idx = max(0, min(len(lanes) - 1, int((max(0.0, ly) + self.tr_scroll_y) // lane_h)))
        lane_id = str(lanes[lane_idx]["lane_id"])

        # Left lane header click: check M / S pills first (`WRK-041`), otherwise select & drag-reorder lane (`WRK-026`)
        if lx < TR_LANE_W:
            self._tr_selected_lane_id = lane_id
            lane_obj = lanes[lane_idx]
            ly_in_lane = (max(0.0, ly) + self.tr_scroll_y) - lane_idx * lane_h
            if btn == "left" and 22.0 <= ly_in_lane <= 44.0:
                hit_mute = (TR_LANE_W - 49.0) <= lx <= (TR_LANE_W - 27.0)
                hit_solo = (TR_LANE_W - 26.0) <= lx <= (TR_LANE_W - 4.0)
                if hit_mute or hit_solo:
                    cur_m, cur_s = self._tr_lane_mute_solo(tr, lane_obj)
                    new_m = (not cur_m) if hit_mute else cur_m
                    new_s = (not cur_s) if hit_solo else cur_s
                    if tr.is_editable:
                        if hit_mute:
                            self.run_command(
                                format_command("track.update_lane", tr.id, lane_id=lane_id, mute=new_m),
                                ctx=ctx,
                                toast=False,
                            )
                        else:
                            self.run_command(
                                format_command("track.update_lane", tr.id, lane_id=lane_id, solo=new_s),
                                ctx=ctx,
                                toast=False,
                            )
                    else:
                        ov = self._tr_derived_lane_ms.setdefault(tr.id, {})
                        if new_m or new_s:
                            ov[lane_id] = (new_m, new_s)
                        else:
                            ov.pop(lane_id, None)
                        self._sync_live_audio_if_needed()
                        self._render_studio(ctx)
                    return
            if btn == "right":
                self.open_context_menu(tr.id, sx, sy)
            elif btn == "left" and tr.is_editable and len(lanes) > 1:
                self._tr_drag = {
                    "kind": "lane",
                    "lane_id": lane_id,
                    "last_idx": lane_idx,
                }
            return

        beat = max(0.0, self.tr_left_beat + (lx - TR_LANE_W) / max(10.0, self.tr_px_per_beat))
        # Hit-test clips on this lane
        for cl in reversed(list(tr.payload.get("clips") or ())):
            if str(cl.get("lane_id")) != lane_id:
                continue
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            if sb - lead_b <= beat <= sb + core_b + tail_b:
                cid = str(cl.get("clip_id"))
                self._tr_selected_lane_id = lane_id
                if shift_held and btn == "left":
                    if cid in self._tr_selected_clip_ids:
                        self._tr_selected_clip_ids.discard(cid)
                    else:
                        self._tr_selected_clip_ids.add(cid)
                    return
                if cid not in self._tr_selected_clip_ids:
                    self._tr_selected_clip_ids = {cid}
                    self._tr_selected_auto_ids.clear()
                if btn == "right":
                    src_id = str(cl.get("source_node_id", ""))
                    self.open_context_menu(src_id if src_id in self.controller.graph else tr.id, sx, sy)
                elif btn == "left" and tr.is_editable:
                    total_sel = len(self._tr_selected_clip_ids) + len(self._tr_selected_auto_ids)
                    if total_sel > 1:
                        self._tr_drag = {
                            "kind": "move_group",
                            "clips": sorted(self._tr_selected_clip_ids),
                            "autos": sorted(self._tr_selected_auto_ids),
                            "start_beat": beat,
                            "start_lane_idx": lane_idx,
                            "applied_db": 0.0,
                            "applied_dl": 0,
                        }
                    else:
                        self._tr_drag = {
                            "kind": "clip",
                            "clip_id": cid,
                            "orig_beat": sb,
                            "start_beat": beat,
                            "last_beat": sb,
                            "last_lane": lane_id,
                        }
                return

        # Hit-test automation blocks on this lane (supports dragging across beats AND across lanes — `WRK-033`!)
        for au in reversed(list(tr.payload.get("automations") or ())):
            if str(au.get("lane_id")) != lane_id:
                continue
            sb = float(au.get("start_beat", 0.0))
            db = float(au.get("duration_beats", 4.0))
            if sb <= beat <= sb + db:
                aid = str(au.get("auto_id"))
                self._tr_selected_lane_id = lane_id
                if shift_held and btn == "left":
                    if aid in self._tr_selected_auto_ids:
                        self._tr_selected_auto_ids.discard(aid)
                    else:
                        self._tr_selected_auto_ids.add(aid)
                    return
                if aid not in self._tr_selected_auto_ids:
                    self._tr_selected_auto_ids = {aid}
                    self._tr_selected_clip_ids.clear()
                if btn == "right":
                    cnid = str(au.get("curve_node_id", ""))
                    self.open_context_menu(cnid if cnid in self.controller.graph else tr.id, sx, sy)
                elif btn == "left" and tr.is_editable:
                    total_sel = len(self._tr_selected_clip_ids) + len(self._tr_selected_auto_ids)
                    if total_sel > 1:
                        self._tr_drag = {
                            "kind": "move_group",
                            "clips": sorted(self._tr_selected_clip_ids),
                            "autos": sorted(self._tr_selected_auto_ids),
                            "start_beat": beat,
                            "start_lane_idx": lane_idx,
                            "applied_db": 0.0,
                            "applied_dl": 0,
                        }
                    else:
                        self._tr_drag = {
                            "kind": "auto",
                            "auto_id": aid,
                            "orig_beat": sb,
                            "start_beat": beat,
                            "last_beat": sb,
                            "last_lane": lane_id,
                        }
                return

        # Shift+Drag on empty grid starts Track marquee multi-selection box!
        if btn == "left" and shift_held:
            self._tr_marquee = {"x0": lx, "y0": ly, "x1": lx, "y1": ly}
            self._tr_selected_clip_ids.clear()
            self._tr_selected_auto_ids.clear()
            return

        self._tr_selected_lane_id = lane_id
        self._tr_selected_clip_ids.clear()
        self._tr_selected_auto_ids.clear()
        if btn == "right":
            self.open_context_menu(tr.id, sx, sy)

    def _handle_track_pointer_move(self, ctx: Any, lx: float, ly: float) -> None:
        tr = self._active_track()
        if tr is None or not tr.is_editable or not self._tr_drag:
            return
        lanes = list(tr.payload.get("lanes") or [])
        if not lanes:
            return
        lane_h = self._tr_lane_h(tr)
        lane_idx = max(0, min(len(lanes) - 1, int((max(0.0, ly) + self.tr_scroll_y) // lane_h)))
        kind = str(self._tr_drag.get("kind") or "clip")
        if kind == "lane":
            if lane_idx != int(self._tr_drag["last_idx"]):
                self._tr_drag["last_idx"] = lane_idx
                self.run_command(
                    format_command("track.move_lane", tr.id, lane_id=str(self._tr_drag["lane_id"]), index=lane_idx),
                    ctx=ctx,
                    toast=False,
                )
            return
        beat = max(0.0, self.tr_left_beat + (lx - TR_LANE_W) / max(10.0, self.tr_px_per_beat))
        if kind == "move_group":
            raw_db = round((beat - float(self._tr_drag["start_beat"])) * 2.0) / 2.0
            raw_dl = lane_idx - int(self._tr_drag["start_lane_idx"])
            step_db = raw_db - float(self._tr_drag["applied_db"])
            step_dl = raw_dl - int(self._tr_drag["applied_dl"])
            if abs(step_db) > 1e-6 or step_dl != 0:
                res = self.run_command(
                    format_command(
                        "track.move_many",
                        tr.id,
                        clips=",".join(self._tr_drag["clips"]) if self._tr_drag["clips"] else None,
                        autos=",".join(self._tr_drag["autos"]) if self._tr_drag["autos"] else None,
                        dbeat=step_db,
                        dlane=step_dl,
                    ),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self._tr_drag["applied_db"] = raw_db
                    self._tr_drag["applied_dl"] = raw_dl
            return
        new_lane = str(lanes[lane_idx]["lane_id"])
        delta_b = beat - float(self._tr_drag["start_beat"])
        new_beat = max(0.0, round((float(self._tr_drag["orig_beat"]) + delta_b) * 2.0) / 2.0)
        if abs(new_beat - float(self._tr_drag["last_beat"])) > 1e-6 or new_lane != str(self._tr_drag["last_lane"]):
            if kind == "auto":
                res = self.run_command(
                    format_command("track.move_auto", tr.id, auto_id=self._tr_drag["auto_id"], beat=new_beat, lane=new_lane),
                    ctx=ctx,
                    toast=False,
                )
                if res.ok:
                    self._tr_drag["last_beat"] = new_beat
                    self._tr_drag["last_lane"] = new_lane
            else:
                self._tr_drag["last_beat"] = new_beat
                self._tr_drag["last_lane"] = new_lane
                self.run_command(
                    format_command("track.move_clip", tr.id, clip_id=self._tr_drag["clip_id"], beat=new_beat, lane=new_lane),
                    ctx=ctx,
                    toast=False,
                )

    def _track_source_score_id(self, track: Node) -> str | None:
        """Return upstream `score` node ID if `track` was derived via `score.to_track` (`SPEC-032`)."""
        orig = track.origin
        if orig is not None and hasattr(orig, "command") and orig.command == "score.to_track":
            sids = orig.inputs.get("score", ())
            if sids:
                return str(sids[0])
        meta_sid = str(track.metadata.get("source_score_id") or "").strip()
        return meta_sid or None

    def _score_mixer_channel_options(self, current_ch: str = "") -> list[tuple[str, str]]:
        """Build `(channel_key, label)` choices from `#project.master` MixBoard for Score staff routing."""
        opts: list[tuple[str, str]] = [("", "Auto")]
        seen: set[str] = {""}
        g = self.controller.graph
        board = self._active_mix_board()
        if board is not None:
            for cid in board.payload.get("channel_ids") or ():
                scid = str(cid)
                if scid in g and g.get(scid).kind == "mix_channel":
                    cn = g.get(scid)
                    ck = str(cn.payload.get("channel_key") or cn.id).strip()
                    if ck and ck not in seen:
                        seen.add(ck)
                        lbl = _display_name(cn)
                        short = lbl if lbl.lower() == ck.lower() else f"{lbl[:10]} ({ck})"
                        opts.append((ck, short))
        cur = (current_ch or "").strip()
        if cur and cur not in seen:
            opts.append((cur, f"{cur} (new)"))
        return opts

    def _render_track_editor(self, ctx: Any, vw: float, vh: float, track: Node) -> None:
        """GPU Multi-Lane Track Arrangement Timeline (`SPEC-017`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        cx, cw = self._content_bounds(vw)
        compact = cw < 1100.0
        src_score_id = self._track_source_score_id(track)
        src_score = g.get(src_score_id) if (src_score_id and src_score_id in g and g.get(src_score_id).kind == "score") else None
        is_tr_derived = track.is_derived
        is_tr_stale = g.is_stale(track.id)

        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x16140E if is_tr_derived else 0x0F172A),
            border_width=1.0,
            border_color=C.from_hex(0xB45309 if is_tr_derived else 0x1E293B),
        )
        tr_opts = [
            (t.id, (_display_name(t)[:15] + "…") if len(_display_name(t)) > 16 else _display_name(t))
            for t in self._tracks()
        ]
        t_sel_w = 156.0 if compact else 188.0
        t_ren_w = 104.0 if compact else 126.0
        t_sel_r = (cx + 6.0, 87.0, t_sel_w, 28.0)
        nb.dropdown("track_sel", "Track", tr_opts, value=track.id, rect=t_sel_r)
        sc.hit_region(f"node:{track.id}", *t_sel_r, capture_drag=False)

        t_ren_r = (t_sel_r[0] + t_sel_w + 5.0, 87.0, t_ren_w, 28.0)
        nb.text_input("track_rename", "", value=_display_name(track), placeholder="Track name...", rect=t_ren_r)

        bx = t_ren_r[0] + t_ren_w + 5.0
        render_r = (vw - 96.0, 87.0, 84.0, 28.0)
        play_tr_r = (render_r[0] - 80.0, 87.0, 74.0, 28.0)

        if is_tr_derived:
            # Derived Track provenance controls (`BUG-043` / `SPEC-032`): jump back to Score, Sync if stale, or Thaw!
            nb.button("btn_new_track", "+ Track", accent=C.from_hex(0x38BDF8), rect=(bx, 87.0, 62.0, 28.0))
            bx += 67.0
            if src_score is not None:
                sc_lbl = f"♬ {_display_name(src_score)[:14]}"
                sc_w = min(148.0, max(90.0, len(sc_lbl) * 6.8 + 18.0))
                nb.button("btn_tr_open_source_score", sc_lbl, accent=C.from_hex(0xD97706), rect=(bx, 87.0, sc_w, 28.0))
                bx += sc_w + 5.0
            nb.button(
                "btn_tr_recompute",
                "↻ Sync!" if is_tr_stale else "↻ Sync",
                accent=C.from_hex(0xEF4444 if is_tr_stale else 0x0EA5E9),
                rect=(bx, 87.0, 66.0, 28.0),
            )
            bx += 71.0
            nb.button("btn_tr_thaw", "Thaw", accent=C.from_hex(0xF59E0B), rect=(bx, 87.0, 54.0, 28.0))
            q_cnt_tr = self.render_queue_count()
            for wid, lbl, acc, rect in [
                (
                    "btn_play_track",
                    "⏳ Load" if self._play_loading else ("■ Stop" if (self.is_playing and self.play_mode == "track") else "▶ Track"),
                    0xF59E0B if self._play_loading else (0xEF4444 if (self.is_playing and self.play_mode == "track") else 0x22C55E),
                    play_tr_r,
                ),
                (
                    "btn_tr_render",
                    f"✦ +Q ({q_cnt_tr})" if q_cnt_tr > 0 else "✦ Render",
                    0x7C3AED if q_cnt_tr > 0 else 0xA855F7,
                    render_r,
                ),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)
        else:
            for wid, lbl, acc, w in [
                ("btn_new_track", "+ Track", 0x38BDF8, 66.0),
                ("btn_tr_add_lane", "+ Lane", 0x64748B, 60.0),
            ]:
                r = (bx, 87.0, w, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
                bx += w + 5.0

            # Track Loop Selection toggle + clear (`WRK-049`)
            bpb_tb = max(1.0, beats_per_bar(str(track.payload.get("time_sig") or "4/4")))
            if self._tr_loop_range is not None:
                lb0, lb1 = self._tr_loop_range
                b_s = int(round(lb0 / bpb_tb)) + 1
                b_e = max(b_s, int(round(lb1 / bpb_tb)))
                lp_lbl = f"↻ B{b_s}–B{b_e}"
                lp_w = max(76.0, len(lp_lbl) * 6.5 + 16.0)
                lp_acc = 0x0891B2 if self._tr_loop_enabled else 0x475569
                nb.button("btn_tr_loop_toggle", lp_lbl, accent=C.from_hex(lp_acc), rect=(bx, 87.0, lp_w, 28.0))
                bx += lp_w + 3.0
                nb.button("btn_tr_loop_clear", "×", accent=C.from_hex(0x334155), rect=(bx, 87.0, 24.0, 28.0))
                bx += 29.0
            else:
                nb.button("btn_tr_loop_toggle", "↻ Loop", accent=C.from_hex(0x334155), rect=(bx, 87.0, 66.0, 28.0))
                bx += 71.0

            # Right side: Automation Preset + Auto + Play Track + Render Mix (Clips & nested Tracks added via green `+` in DAG!)
            auto_r = (play_tr_r[0] - 60.0, 87.0, 54.0, 28.0)
            pre_w = 94.0 if compact else 108.0
            pre_r = (auto_r[0] - pre_w - 4.0, 87.0, pre_w, 28.0)
            pre_opts = [(k, str(v["label"])) for k, v in AUTOMATION_PRESETS.items()]
            nb.dropdown("tr_auto_preset_sel", "", pre_opts, value=self._tr_auto_preset, rect=pre_r)
            q_cnt_tr2 = self.render_queue_count()
            for wid, lbl, acc, rect in [
                ("btn_tr_add_auto", "+ Auto", 0x818CF8, auto_r),
                (
                    "btn_play_track",
                    "⏳ Load" if self._play_loading else ("■ Stop" if (self.is_playing and self.play_mode == "track") else "▶ Track"),
                    0xF59E0B if self._play_loading else (0xEF4444 if (self.is_playing and self.play_mode == "track") else 0x22C55E),
                    play_tr_r,
                ),
                (
                    "btn_tr_render",
                    f"✦ +Q ({q_cnt_tr2})" if q_cnt_tr2 > 0 else "✦ Render",
                    0x7C3AED if q_cnt_tr2 > 0 else 0xA855F7,
                    render_r,
                ),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        # --- Multi-Lane Timeline Card ---
        tx, ty, tw = cx, 124.0, cw
        th = max(230.0, vh - ty - 84.0)
        self._tr_rect = (tx, ty, tw, th)
        sc.rounded_rect(
            tx, ty, tw, th, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.rounded_rect(tx, ty, tw, TR_HEADER_H, fill=C.from_hex(0x111827))

        lanes = list(track.payload.get("lanes") or [])
        clips = list(track.payload.get("clips") or [])
        autos = list(track.payload.get("automations") or [])
        if lanes and (not self._tr_selected_lane_id or not any(ln.get("lane_id") == self._tr_selected_lane_id for ln in lanes)):
            self._tr_selected_lane_id = str(lanes[0]["lane_id"])

        total_beats = self._tr_total_beats(track)
        base_ts = str(track.payload.get("time_sig") or "4/4")
        meter_changes = list(track.payload.get("meter_changes") or ())
        length_bars_tr = max(1, int(round(float(track.payload.get("length_bars", 8.0)))))
        self._set_tr_scroll_y(self.tr_scroll_y, track)
        self._set_tr_left_beat(self.tr_left_beat, track)

        # Header left summary + Time Signature & Mid-Track Meter Change controls (`WRK-027`)
        meter_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
        if base_ts not in TIME_SIG_PRESETS:
            meter_opts.insert(0, (base_ts, base_ts))
        mc_note = f" +{len(meter_changes)}Δ" if meter_changes else ""
        der_note = (" · ƒ SCORE (STALE!)" if is_tr_stale else " · ƒ DERIVED (Score)") if is_tr_derived else ""
        hdr_title = self._trunc(
            f"Arrangement · {len(lanes)}L · {len(clips)}c · {length_bars_tr}b{mc_note}{der_note}",
            max(120.0, tw - 486.0), 11.0, bold=True,
        )
        sc.text(tx + 10, ty + 7, hdr_title, font_size=11.0, bold=True, color=C.from_hex(0xEF4444 if (is_tr_derived and is_tr_stale) else (0xFBBF24 if is_tr_derived else 0xE2E8F0)))

        # Base meter + Mid-track meter change bar picker (`@B5 3/4 +M ×M`)
        mx_ctrl = tx + tw - 468.0
        if tw >= 720.0:
            nb.dropdown("track_meter_sel", "", meter_opts, value=base_ts, rect=(mx_ctrl, ty + 3.0, 56.0, 22.0))
            sc.text(mx_ctrl + 62.0, ty + 8.0, "@B", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            nb.text_input("tr_meter_bar_in", "", value=self._tr_meter_bar_str, rect=(mx_ctrl + 78.0, ty + 3.0, 34.0, 22.0))
            mc_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
            if self._tr_meter_change_ts not in TIME_SIG_PRESETS:
                mc_opts.insert(0, (self._tr_meter_change_ts, self._tr_meter_change_ts))
            nb.dropdown("tr_meter_change_sel", "", mc_opts, value=self._tr_meter_change_ts, rect=(mx_ctrl + 115.0, ty + 3.0, 56.0, 22.0))
            nb.button("btn_tr_add_meter", "+M", accent=C.from_hex(0x7C3AED), rect=(mx_ctrl + 174.0, ty + 3.0, 28.0, 22.0))
            nb.button("btn_tr_rm_meter", "×M", accent=C.from_hex(0x475569), rect=(mx_ctrl + 205.0, ty + 3.0, 28.0, 22.0))

        sc.text(tx + tw - 224, ty + 8, f"{length_bars_tr}b", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
        for wid, lbl, rect in [
            ("btn_tr_bars_dec", "−b", (tx + tw - 196.0, ty + 3.0, 28.0, 22.0)),
            ("btn_tr_bars_inc", "+b", (tx + tw - 164.0, ty + 3.0, 28.0, 22.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(0x334155), rect=rect)
        sc.text(tx + tw - 130, ty + 8, f"{self.tr_px_per_beat:.0f}px", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
        for wid, lbl, rect in [
            ("btn_tr_zoom_out", "−", (tx + tw - 92.0, ty + 3.0, 40.0, 22.0)),
            ("btn_tr_zoom_in", "+", (tx + tw - 48.0, ty + 3.0, 40.0, 22.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(0x475569), rect=rect)

        grid_h = self._tr_grid_h()
        lane_h = self._tr_lane_h(track)
        max_scroll_y = self._tr_max_scroll_y(track)
        has_vscroll = max_scroll_y > 1e-6
        vscroll_w = TR_VSCROLL_W if has_vscroll else 0.0
        grid_x = tx + TR_LANE_W
        grid_w = max(40.0, tw - TR_LANE_W - vscroll_w)
        grid_right = grid_x + grid_w
        ruler_top = ty + TR_HEADER_H
        view_top = ruler_top + TR_RULER_H
        view_bot = view_top + grid_h

        # Compute variable-meter bar grid once for BOTH the dedicated top Bar/Meter Ruler (`BUG-031`) and lanes
        min_bpb = min(
            [beats_per_bar(base_ts)] + [beats_per_bar(m.get("time_sig", "4/4")) for m in meter_changes]
        )
        grid_bars_n = max(length_bars_tr, int(math.ceil(total_beats / max(0.5, min_bpb))) + 1)
        bar_grid = compute_track_bar_grid(grid_bars_n, base_ts, meter_changes)

        # Dedicated top Bar & Meter Ruler strip (`TR_RULER_H = 18 px`) — ALWAYS above lanes & clips (`BUG-031`)!
        sc.rounded_rect(tx + 1, ruler_top, tw - 2, TR_RULER_H, corner_radius=0, fill=C.from_hex(0x0D1526))
        sc.rounded_rect(tx + 1, view_top - 1.0, tw - 2, 1.0, fill=C.from_hex(0x334155))
        sc.text(tx + 9, ruler_top + 4.0, f"Lanes · {base_ts}", font_size=9.0, mono=True, color=C.from_hex(0x64748B))
        sc.push_clip(grid_x, ruler_top, grid_w - 1, TR_RULER_H)
        for bg in bar_grid:
            b_start = float(bg["start_beat"])
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.tr_left_beat) * self.tr_px_per_beat
            if bx_bar > grid_right:
                break
            if bx_bar < grid_x - 60.0:
                continue
            is_mid_change = bool(bg["is_change"]) and int(bg["bar"]) > 1
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(
                    bx_bar, ruler_top, 2.0 if is_mid_change else 1.5, TR_RULER_H,
                    fill=C.from_hex(0xA855F7 if is_mid_change else 0x334155),
                )
            bar_lbl = f"B{bg['bar']} {bg['time_sig']}" if bg["is_change"] else f"B{bg['bar']}"
            if is_mid_change:
                pill_w = max(44.0, len(bar_lbl) * 6.2 + 8.0)
                sc.rounded_rect(bx_bar + 2.0, ruler_top + 2.0, pill_w, 14.0, corner_radius=3.0, fill=C.from_hex(0x6B21A8))
                sc.text(bx_bar + 5.0, ruler_top + 3.5, bar_lbl, font_size=9.0, mono=True, bold=True, color=C.from_hex(0xF3E8FF))
            else:
                sc.text(bx_bar + 4.0, ruler_top + 3.5, bar_lbl, font_size=9.0, mono=True, color=C.from_hex(0x94A3B8 if bg["is_change"] else 0x64748B))
        # Loop Selection Bracket on Track Ruler (`WRK-049`)
        if self._tr_loop_range is not None:
            lb0, lb1 = self._tr_loop_range
            lx0 = grid_x + (lb0 - self.tr_left_beat) * self.tr_px_per_beat
            lx1 = grid_x + (lb1 - self.tr_left_beat) * self.tr_px_per_beat
            if lx1 >= grid_x and lx0 <= grid_right:
                cx0 = max(grid_x, lx0)
                cx1 = min(grid_right, lx1)
                if cx1 > cx0 + 1.0:
                    fill_lp = C(34, 211, 238, 72) if self._tr_loop_enabled else C(100, 116, 139, 55)
                    cap_lp = C.from_hex(0x22D3EE if self._tr_loop_enabled else 0x64748B)
                    sc.rounded_rect(cx0, ruler_top, cx1 - cx0, TR_RULER_H, fill=fill_lp)
                    sc.rounded_rect(cx0, ruler_top, cx1 - cx0, 2.5, fill=cap_lp)
                    if grid_x <= lx0 <= grid_right:
                        sc.rounded_rect(lx0, ruler_top, 2.5, TR_RULER_H, fill=cap_lp)
                    if grid_x <= lx1 <= grid_right:
                        sc.rounded_rect(lx1 - 2.5, ruler_top, 2.5, TR_RULER_H, fill=cap_lp)
        # Section Marker flags on Track Ruler (`WRK-047`)
        tr_markers = list(track.payload.get("markers") or ())
        mk_palette = (0xF59E0B, 0x10B981, 0x38BDF8, 0xEC4899, 0xA855F7, 0xF97316)
        for m_idx, mk in enumerate(tr_markers):
            mb = float(mk.get("beat", 0.0))
            mx = grid_x + (mb - self.tr_left_beat) * self.tr_px_per_beat
            if mx < grid_x - 80.0 or mx > grid_right:
                continue
            col_hex = mk_palette[m_idx % len(mk_palette)]
            raw_c = str(mk.get("color") or "").strip().lstrip("#")
            if len(raw_c) == 6:
                try:
                    col_hex = int(raw_c, 16)
                except ValueError:
                    pass
            mlbl = f"▶ {str(mk.get('label', 'Sec'))}"
            pill_w = max(34.0, min(110.0, len(mlbl) * 5.8 + 8.0))
            is_sel_mk = self._tr_selected_marker_beat is not None and abs(self._tr_selected_marker_beat - mb) <= 0.05
            sc.rounded_rect(
                mx, ruler_top + 1.5, pill_w, 15.0, corner_radius=3.0,
                fill=C.from_hex(col_hex),
                border_width=1.6 if is_sel_mk else 0.0,
                border_color=C.from_hex(0xF8FAFC) if is_sel_mk else C(0, 0, 0, 0),
            )
            sc.text(
                mx + 4.0, ruler_top + 3.0,
                self._trunc(mlbl, pill_w - 6.0, 8.8, bold=True),
                font_size=8.8, bold=True, color=C.from_hex(0x0B1120),
            )
        sc.pop_clip()
        sc.hit_region("track_ruler", grid_x, ruler_top, grid_w, TR_RULER_H, capture_drag=True, cursor="ew-resize")

        sc.push_clip(tx + 1, view_top, tw - 2 - vscroll_w, grid_h)
        # Lane rows & left headers (culled to vertical viewport, strictly below Bar/Meter Ruler)
        lane_ms_map: dict[str, tuple[bool, bool]] = {
            str(ln["lane_id"]): self._tr_lane_mute_solo(track, ln) for ln in lanes
        }
        any_lane_solo = any(s for _m, s in lane_ms_map.values())
        silenced_lanes: set[str] = {
            lid for lid, (m_f, s_f) in lane_ms_map.items() if m_f or (any_lane_solo and not s_f)
        }
        lane_y_map: dict[str, float] = {}
        for idx, ln in enumerate(lanes):
            lid = str(ln["lane_id"])
            ly = view_top + idx * lane_h - self.tr_scroll_y
            if ly + lane_h < view_top or ly > view_bot:
                continue
            lane_y_map[lid] = ly
            is_sel_lane = lid == self._tr_selected_lane_id
            is_l_mut, is_l_sol = lane_ms_map[lid]
            is_l_silenced = lid in silenced_lanes
            sc.rounded_rect(
                tx + 1, ly, TR_LANE_W - 2, lane_h - 2,
                fill=C.from_hex(0x0C1322 if is_l_silenced else (0x16243D if is_sel_lane else 0x111827)),
                border_width=1.0 if is_sel_lane else 0.5,
                border_color=C.from_hex(0x38BDF8 if is_sel_lane else 0x1E293B),
            )
            lbl_l = self._trunc(str(ln.get("label", lid)), TR_LANE_W - 16.0, 10.5, bold=True)
            sc.text(
                tx + 8, ly + 6, lbl_l, font_size=10.5, bold=True,
                color=C.from_hex(0x64748B if is_l_silenced else (0xF8FAFC if is_sel_lane else 0xCBD5E1)),
            )
            ch_l = self._trunc(f"ch:{ln.get('default_channel', 'main')}", TR_LANE_W - 60.0, 9.0, mono=True)
            sc.text(
                tx + 8, ly + 27, ch_l, font_size=9.0, mono=True,
                color=C.from_hex(0x475569 if is_l_silenced else (0x38BDF8 if is_sel_lane else 0x64748B)),
            )
            # Lane Mute (`M`) & Solo (`S`) toggle pills (`WRK-041`)
            m_x = tx + TR_LANE_W - 48.0
            s_x = tx + TR_LANE_W - 25.0
            ms_y = ly + 23.0
            sc.rounded_rect(
                m_x, ms_y, 20.0, 20.0, corner_radius=4.0,
                fill=C.from_hex(0xDC2626 if is_l_mut else 0x1E293B),
                border_width=0.6, border_color=C.from_hex(0xF87171 if is_l_mut else 0x334155),
            )
            sc.text(m_x + 5.5, ms_y + 4.0, "M", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_l_mut else 0x94A3B8))
            sc.rounded_rect(
                s_x, ms_y, 20.0, 20.0, corner_radius=4.0,
                fill=C.from_hex(0xD97706 if is_l_sol else 0x1E293B),
                border_width=0.6, border_color=C.from_hex(0xFBBF24 if is_l_sol else 0x334155),
            )
            sc.text(s_x + 6.0, ms_y + 4.0, "S", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC if is_l_sol else 0x94A3B8))

            sc.rounded_rect(
                grid_x, ly, grid_w, lane_h - 2,
                fill=C.from_hex(0x070B14 if is_l_silenced else (0x0E1729 if idx % 2 == 0 else 0x0A111F)),
            )

        # Clipped variable-meter beat grid, clips & automation ramps (`WRK-027`)
        sc.push_clip(grid_x, view_top, grid_w - 1, grid_h)
        for bg in bar_grid:
            b_start = float(bg["start_beat"])
            b_dur = float(bg["dur_beats"])
            b_step = float(bg["beat_step"])
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.tr_left_beat) * self.tr_px_per_beat
            if bx_bar > grid_right:
                break
            b_end_x = grid_x + (b_start + b_dur - self.tr_left_beat) * self.tr_px_per_beat
            if b_end_x < grid_x - 2.0:
                continue
            is_mid_change = bool(bg["is_change"]) and int(bg["bar"]) > 1
            sub_b = b_step
            while sub_b < b_dur - 1e-4:
                bx_s = grid_x + (b_start + sub_b - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= bx_s <= grid_right:
                    sc.rounded_rect(bx_s, view_top, 1.0, grid_h, fill=C.from_hex(0x172033))
                sub_b += b_step
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(
                    bx_bar, view_top, 2.0 if is_mid_change else 1.5, grid_h,
                    fill=C.from_hex(0xA855F7 if is_mid_change else 0x334155),
                )

        # Draw clips (with distinct translucent Lead-In `esihäntä` and Tail `häntä` regions + boundary markers!)
        palette = [0x0284C7, 0x059669, 0x7C3AED, 0xD97706, 0x0EA5E9]
        wf_col = C(240, 249, 255, 115)
        wf_tail_col = C(226, 232, 240, 62)
        for idx, cl in enumerate(clips):
            lid = str(cl.get("lane_id", ""))
            if lid not in lane_y_map:
                continue
            ly = lane_y_map[lid]
            sb = float(cl.get("start_beat", 0.0))
            lead_b, core_b, tail_b = self._clip_timing_beats(cl)
            db = core_b + tail_b
            cx_core = grid_x + (sb - self.tr_left_beat) * self.tr_px_per_beat
            cw_lead = lead_b * self.tr_px_per_beat
            cw_core = max(18.0, core_b * self.tr_px_per_beat)
            cw_tail = tail_b * self.tr_px_per_beat
            cx_lead = cx_core - cw_lead
            cx_core_end = cx_core + cw_core
            cx_tail_end = cx_core_end + cw_tail
            if cx_tail_end < grid_x or cx_lead > grid_right:
                continue
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            src_node = g.get(src_id) if (src_id and src_id in g) else None
            is_nested_tr = src_node is not None and src_node.kind == "track"
            q_st = self.render_node_status(src_id) if src_id else None
            q_pos = self.render_queue_position(src_id) if q_st == "queued" else -1
            is_pending = src_node is not None and src_node.kind == "realization" and bool(src_node.payload.get("pending"))
            stale = src_id in g and g.is_stale(src_id)
            is_sel = str(cl.get("clip_id")) in self._tr_selected_clip_ids
            is_missing = src_node is None
            is_clip_silenced = lid in silenced_lanes
            if is_missing:
                col, bdr_col = 0x7F1D1D, 0xF87171
            elif is_clip_silenced:
                col, bdr_col = 0x1E293B, 0x475569
            elif q_st == "rendering":
                col, bdr_col = 0x6D28D9, 0xE9D5FF
            elif q_st == "queued":
                col, bdr_col = 0x1D4ED8, 0x7DD3FC
            elif is_pending:
                col, bdr_col = 0x334155, 0x94A3B8
            elif stale:
                col, bdr_col = 0xB45309, 0xFCD34D
            elif is_nested_tr:
                col, bdr_col = 0x0F766E, 0x2DD4BF
            else:
                col, bdr_col = palette[idx % len(palette)], 0x7DD3FC
            ch0 = max(24.0, lane_h - 18.0)

            # 1) Translucent Lead-In ("esihäntä") before musical downbeat `sb`
            if cw_lead >= 2.0:
                sc.rounded_rect(
                    cx_lead, ly + 11.0, cw_lead + 3.0, max(16.0, ch0 - 6.0), corner_radius=4.0,
                    fill=C(13, 148, 136, 78),
                    border_width=1.0,
                    border_color=C.from_hex(0x2DD4BF),
                )

            # 2) Translucent Tail ("häntä") after musical core end
            if cw_tail >= 2.0:
                sc.rounded_rect(
                    cx_core_end - 3.0, ly + 11.0, cw_tail + 3.0, max(16.0, ch0 - 6.0), corner_radius=4.0,
                    fill=C(100, 116, 139, 76),
                    border_width=1.0,
                    border_color=C.from_hex(0xF59E0B),
                )

            # 3) Solid Musical Core Body `[cx_core, cx_core_end]`
            sc.rounded_rect(
                cx_core, ly + 8.0, cw_core, ch0, corner_radius=6.0,
                fill=C.from_hex(col),
                border_width=2.0 if (is_sel or q_st) else 1.0,
                border_color=C.from_hex(0xF8FAFC if is_sel else bdr_col),
            )

            # Peak waveform silhouette across full audio span (`[cx_lead, cx_tail_end]`), dimmed in lead-in & tail!
            full_w = max(1.0, cx_tail_end - cx_lead)
            if src_id in g and g.get(src_id).kind == "realization" and full_w >= 48.0:
                sha = str(g.get(src_id).payload.get("audio_sha256", ""))
                peaks = self._get_clip_peaks(sha)
                if peaks:
                    n_bars = min(len(peaks), max(8, int((full_w - 8.0) // 6.0)))
                    bar_step = (full_w - 8.0) / max(1, n_bars)
                    bar_w = max(1.5, bar_step - 1.5)
                    wf_top = ly + 32.0
                    wf_h = max(10.0, ch0 - 30.0)
                    wf_mid = wf_top + wf_h * 0.5
                    base_x = cx_lead + 4.0
                    bi_start = max(0, int(math.floor((grid_x - base_x) / max(1e-6, bar_step))))
                    bi_end = min(n_bars, int(math.ceil((grid_right - base_x) / max(1e-6, bar_step))) + 1)
                    n_peaks = len(peaks)
                    for bi in range(bi_start, bi_end):
                        bx_p = base_x + bi * bar_step
                        in_core = cx_core <= bx_p <= cx_core_end
                        pk = peaks[(bi * n_peaks) // n_bars]
                        bh = max(2.0, wf_h * 0.85 * pk)
                        sc.rounded_rect(
                            bx_p,
                            wf_mid - bh * 0.5,
                            bar_w,
                            bh,
                            fill=wf_col if in_core else wf_tail_col,
                        )

            # 4) Crisp vertical boundary markers for Lead-In downbeat & Tail start!
            if cw_lead >= 2.0 and grid_x <= cx_core <= grid_right:
                sc.rounded_rect(cx_core - 1.0, ly + 6.0, 2.0, ch0 + 4.0, fill=C.from_hex(0x2DD4BF))
                if cw_lead >= 26.0:
                    lead_s_disp = lead_b * 60.0 / max(30.0, self._get_bpm())
                    sc.text(cx_lead + 4.0, ly + 14.0, f"-{lead_s_disp:.1f}s", font_size=8.5, mono=True, color=C.from_hex(0x99F6E4))
            if cw_tail >= 2.0 and grid_x <= cx_core_end <= grid_right:
                sc.rounded_rect(cx_core_end - 1.0, ly + 6.0, 2.0, ch0 + 4.0, fill=C.from_hex(0xFBBF24))
                if cw_tail >= 30.0:
                    tail_s_disp = tail_b * 60.0 / max(30.0, self._get_bpm())
                    sc.text(cx_core_end + 4.0, ly + 14.0, f"+{tail_s_disp:.1f}s", font_size=8.5, mono=True, color=C.from_hex(0xFDE68A))

            cl_lbl = ("▤ " if is_nested_tr else "") + self._clip_display_label(cl)
            if len(cl_lbl) > max(6, int(cw_core // 7)):
                cl_lbl = cl_lbl[: max(5, int(cw_core // 7) - 1)] + "…"
            sc.text(cx_core + 7.0, ly + 12.0, cl_lbl, font_size=10.5, bold=True, color=C.from_hex(0x94A3B8 if is_clip_silenced else 0xF8FAFC))
            if cw_core >= 58.0:
                if is_missing:
                    sub_t = "⚠ Missing Take (Sync!)"
                elif is_nested_tr and src_node is not None:
                    n_sub = len(src_node.payload.get("clips") or ())
                    ch_ov = str(cl.get("channel") or "").strip()
                    ch_txt = f"ch: {ch_ov}" if ch_ov else f"nested · {n_sub}c"
                    sub_t = f"{core_b:.1f}b · {ch_txt}"
                else:
                    sub_t = (
                        "◌ RENDERING..."
                        if q_st == "rendering"
                        else (
                            f"↻ QUEUED #{q_pos}"
                            if q_st == "queued"
                            else ("○ EMPTY" if is_pending else f"{core_b:.1f}b · {cl.get('channel', '')}")
                        )
                    )
                sc.text(
                    cx_core + 7.0, ly + 26.0, sub_t, font_size=9.0, mono=True,
                    color=C.from_hex(0xFECACA if is_missing else (0x99F6E4 if is_nested_tr else 0xE0F2FE)),
                )

        # Draw automation blocks with sloped ramp preview & selection state (`SPEC-018`)
        for au in autos:
            lid = str(au.get("lane_id", ""))
            if lid not in lane_y_map:
                continue
            ly = lane_y_map[lid]
            sb = float(au.get("start_beat", 0.0))
            db = float(au.get("duration_beats", 4.0))
            ax0 = grid_x + (sb - self.tr_left_beat) * self.tr_px_per_beat
            aw0 = max(28.0, db * self.tr_px_per_beat)
            if ax0 + aw0 < grid_x or ax0 > grid_right:
                continue
            ah0 = max(24.0, lane_h - 18.0)
            is_sel_au = str(au.get("auto_id")) in self._tr_selected_auto_ids
            sc.rounded_rect(
                ax0, ly + 8.0, aw0, ah0, corner_radius=5.0,
                fill=C(49, 24, 89, 220),
                border_width=2.0 if is_sel_au else 1.2,
                border_color=C.from_hex(0xF8FAFC if is_sel_au else 0xA855F7),
            )
            sc.text(ax0 + 6.0, ly + 12.0, str(au.get("label") or f"{au.get('channel')}.{au.get('param')}")[:20], font_size=9.5, mono=True, bold=True, color=C.from_hex(0xE9D5FF))
            # Render real multi-breakpoint automation curve polyline inside block (`SPEC-028`)
            cnid = str(au.get("curve_node_id") or "")
            pts = sorted(
                list(g.get(cnid).payload.get("points") or ()) if (cnid in g and g.get(cnid).kind == "curve") else [],
                key=lambda pt: float(pt.get("beat", 0.0)),
            )
            ramp_top = ly + 26.0
            ramp_h = max(10.0, ah0 - 24.0)
            if pts:
                vals = [float(pt.get("value", 0.0)) for pt in pts]
                lo_v, hi_v = min(vals), max(vals)
                if abs(hi_v - lo_v) < 1e-4:
                    lo_v, hi_v = lo_v - 1.0, hi_v + 1.0
                span_v = hi_v - lo_v
                c_dur = max(0.01, float(db))
                poly_pts: list[tuple[float, float]] = []
                for pi, pt in enumerate(pts):
                    pb = max(0.0, min(c_dur, float(pt.get("beat", 0.0))))
                    pv = float(pt.get("value", 0.0))
                    px_p = ax0 + 6.0 + (pb / c_dur) * max(4.0, aw0 - 12.0)
                    py_p = ramp_top + ramp_h * (1.0 - (pv - lo_v) / span_v)
                    if pi > 0 and str(pts[pi - 1].get("interp", "linear")).lower() == "step":
                        poly_pts.append((px_p, poly_pts[-1][1]))
                    poly_pts.append((px_p, py_p))
                if len(poly_pts) >= 2:
                    sc.polyline(poly_pts, stroke_width=2.0, color=C.from_hex(0xD8B4FE))
                for px_p, py_p in poly_pts:
                    sc.rounded_rect(px_p - 2.0, py_p - 2.0, 4.0, 4.0, corner_radius=2.0, fill=C.from_hex(0xF5D0FE))
        if self._tr_marquee is not None:
            mx0 = tx + min(self._tr_marquee["x0"], self._tr_marquee["x1"])
            my0 = view_top + min(self._tr_marquee["y0"], self._tr_marquee["y1"])
            mw0 = abs(self._tr_marquee["x1"] - self._tr_marquee["x0"])
            mh0 = abs(self._tr_marquee["y1"] - self._tr_marquee["y0"])
            sc.rounded_rect(
                mx0, my0, max(2.0, mw0), max(2.0, mh0), corner_radius=3.0,
                fill=C(56, 189, 248, 48), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
        sc.pop_clip()
        sc.pop_clip()

        # Optional right-edge vertical scrollbar (`track_vscroll`) when lanes overflow viewport
        if has_vscroll:
            vs_x = tx + tw - TR_VSCROLL_W - 1.0
            sc.rounded_rect(vs_x, view_top, TR_VSCROLL_W, grid_h, fill=C.from_hex(0x0A101E))
            total_h = max(grid_h, len(lanes) * lane_h)
            thumb_h = max(24.0, (grid_h - 4.0) * min(1.0, grid_h / max(1.0, total_h)))
            max_v_travel = max(0.0, (grid_h - 4.0) - thumb_h)
            thumb_y = view_top + 2.0 + (self.tr_scroll_y / max_scroll_y) * max_v_travel
            sc.rounded_rect(
                vs_x + 2.0, thumb_y, TR_VSCROLL_W - 4.0, thumb_h, corner_radius=3.0,
                fill=C.from_hex(0x38BDF8 if self._tr_vscroll_drag else 0x64748B),
            )
            sc.hit_region("track_vscroll", vs_x, view_top, TR_VSCROLL_W, grid_h, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Bottom horizontal scrollbar (`track_hscroll`)
        hs_y = view_top + grid_h
        sc.rounded_rect(tx + 1, hs_y, tw - 2, TR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        sc.text(tx + 8, hs_y + 1, f"b{self.tr_left_beat:.1f}", font_size=8.5, mono=True, color=C.from_hex(0x64748B))
        vis_b = self._tr_visible_beats(track)
        max_left = max(0.0, total_beats - vis_b)
        thumb_w = max(28.0, (grid_w - 4.0) * min(1.0, vis_b / max(0.01, total_beats)))
        max_travel = max(0.0, (grid_w - 4.0) - thumb_w)
        thumb_x = grid_x + 2.0 + (0.0 if max_left <= 1e-6 else (self.tr_left_beat / max_left) * max_travel)
        sc.rounded_rect(thumb_x, hs_y + 2.0, thumb_w, TR_HSCROLL_H - 4.0, corner_radius=3.0, fill=C.from_hex(0x38BDF8 if (self._tr_hscroll_drag or max_left > 1e-6) else 0x1E293B))

        sc.hit_region("track_timeline", tx, view_top, tw - vscroll_w, grid_h, capture_drag=True, capture_wheel=True, cursor="pointer")
        # Loop Selection shaded region & boundary lines down Track lanes (`WRK-049`)
        if self._tr_loop_range is not None and self._tr_loop_enabled:
            lb0, lb1 = self._tr_loop_range
            lx0 = grid_x + (lb0 - self.tr_left_beat) * self.tr_px_per_beat
            lx1 = grid_x + (lb1 - self.tr_left_beat) * self.tr_px_per_beat
            if lx1 >= grid_x and lx0 <= grid_right:
                sc.push_clip(grid_x, view_top, grid_w - 1, grid_h)
                cx0 = max(grid_x, lx0)
                cx1 = min(grid_right, lx1)
                if cx1 > cx0 + 1.0:
                    sc.rounded_rect(cx0, view_top, cx1 - cx0, grid_h, fill=C(34, 211, 238, 16))
                if grid_x <= lx0 <= grid_right:
                    sc.rounded_rect(lx0, view_top, 1.5, grid_h, fill=C(34, 211, 238, 170))
                if grid_x <= lx1 <= grid_right:
                    sc.rounded_rect(lx1 - 1.5, view_top, 1.5, grid_h, fill=C(34, 211, 238, 170))
                sc.pop_clip()
        # Subtle vertical section marker guide lines down the Track lanes (`WRK-047`)
        if tr_markers:
            sc.push_clip(grid_x, view_top, grid_w - 1, grid_h)
            for m_idx, mk in enumerate(tr_markers):
                mb = float(mk.get("beat", 0.0))
                mx = grid_x + (mb - self.tr_left_beat) * self.tr_px_per_beat
                if grid_x <= mx <= grid_right:
                    col_hex = mk_palette[m_idx % len(mk_palette)]
                    raw_c = str(mk.get("color") or "").strip().lstrip("#")
                    if len(raw_c) == 6:
                        try:
                            col_hex = int(raw_c, 16)
                        except ValueError:
                            pass
                    r_c = (col_hex >> 16) & 0xFF
                    g_c = (col_hex >> 8) & 0xFF
                    b_c = col_hex & 0xFF
                    sc.rounded_rect(mx, view_top, 1.4, grid_h, fill=C(r_c, g_c, b_c, 115))
            sc.pop_clip()
        sc.hit_region("track_hscroll", grid_x, hs_y, grid_w, TR_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Bottom Selected Marker or Lane Editor + Active Take Bar (`WRK-026` + `WRK-047`)
        bar_y = ty + th + 6.0
        sc.rounded_rect(tx, bar_y, tw, 32.0, corner_radius=6, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B))
        sel_lane_obj = next((ln for ln in lanes if str(ln.get("lane_id")) == self._tr_selected_lane_id), None)
        sel_marker_obj = (
            next((m for m in tr_markers if abs(float(m.get("beat", -999)) - self._tr_selected_marker_beat) <= 0.05), None)
            if (self._tr_selected_marker_beat is not None and track.is_editable)
            else None
        )
        lx_b = tx + 8.0
        if sel_marker_obj is not None:
            mk_b = float(sel_marker_obj.get("beat", 0.0))
            mk_bar = int(round(mk_b / max(1.0, beats_per_bar(base_ts)))) + 1
            sc.text(lx_b, bar_y + 9.0, f"▶ Marker B{mk_bar}", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xFBBF24))
            lx_b += 78.0
            mk_in_w = 160.0 if not compact else 128.0
            nb.text_input("tr_marker_label_in", "", value=str(sel_marker_obj.get("label", "")), placeholder="Section name + Enter", rect=(lx_b, bar_y + 3.0, mk_in_w, 26.0))
            lx_b += mk_in_w + 8.0
            cur_mk_c = str(sel_marker_obj.get("color") or "#F59E0B").upper()
            mk_col_opts = [
                ("#F59E0B", "Amber"),
                ("#10B981", "Emerald"),
                ("#38BDF8", "Sky"),
                ("#EC4899", "Pink"),
                ("#A855F7", "Violet"),
                ("#F97316", "Orange"),
            ]
            if not any(k == cur_mk_c for k, _ in mk_col_opts):
                cur_mk_c = "#F59E0B"
            nb.dropdown("tr_marker_color_sel", "", mk_col_opts, value=cur_mk_c, rect=(lx_b, bar_y + 3.0, 88.0, 26.0))
            lx_b += 94.0
            nb.button("btn_tr_marker_loop", "↻ Loop", accent=C.from_hex(0x0891B2), rect=(lx_b, bar_y + 3.0, 62.0, 26.0))
            lx_b += 66.0
            nb.button("btn_tr_marker_del", "× Del", accent=C.from_hex(0xDC2626), rect=(lx_b, bar_y + 3.0, 50.0, 26.0))
            lx_b += 54.0
            nb.button("btn_tr_marker_done", "✓ Done", accent=C.from_hex(0x334155), rect=(lx_b, bar_y + 3.0, 58.0, 26.0))
            lx_b += 64.0
            sc.text(lx_b, bar_y + 9.0, "Enter = save · Drag ruler to loop", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
            return
        if sel_lane_obj is not None and track.is_editable:
            sc.text(lx_b, bar_y + 9.0, "Lane", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            lx_b += 34.0
            ln_in_w = 132.0 if not compact else 108.0
            nb.text_input("tr_lane_label_in", "", value=str(sel_lane_obj.get("label", "")), rect=(lx_b, bar_y + 3.0, ln_in_w, 26.0))
            lx_b += ln_in_w + 8.0
            sc.text(lx_b, bar_y + 9.0, "Ch", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            lx_b += 20.0
            ch_in_w = 96.0 if not compact else 80.0
            nb.text_input("tr_lane_ch_in", "", value=str(sel_lane_obj.get("default_channel", "")), rect=(lx_b, bar_y + 3.0, ch_in_w, 26.0))
            lx_b += ch_in_w + 6.0
            for wid, lbl, acc, bw_b in [
                ("btn_tr_lane_up", "↑", 0x334155, 26.0),
                ("btn_tr_lane_down", "↓", 0x334155, 26.0),
                ("btn_tr_lane_del", "× Del", 0xDC2626 if len(lanes) > 1 else 0x334155, 50.0),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx_b, bar_y + 3.0, bw_b, 26.0))
                lx_b += bw_b + 4.0
            sc.rounded_rect(lx_b + 2.0, bar_y + 5.0, 1.0, 22.0, fill=C.from_hex(0x334155))
            lx_b += 10.0

        sel_count = len(self._tr_selected_clip_ids) + len(self._tr_selected_auto_ids)
        if track.is_editable and (sel_count > 0 or self._tr_clipboard):
            for wid, lbl, acc, bw_c, enabled_c in [
                ("btn_tr_copy", "Copy", 0x334155, 44.0, sel_count > 0),
                ("btn_tr_paste", "Paste", 0x0284C7, 46.0, self._tr_clipboard is not None),
                ("btn_tr_dup", "Dup", 0x4F46E5, 38.0, sel_count > 0),
            ]:
                if enabled_c and lx_b + bw_c < tx + tw - 190.0:
                    nb.button(wid, lbl, accent=C.from_hex(acc), rect=(lx_b, bar_y + 3.0, bw_c, 26.0))
                    lx_b += bw_c + 4.0
        if self._tr_selected_auto_id and lx_b + 86.0 < tx + tw - 110.0:
            nb.button("btn_tr_edit_curve", "✎ Curve", accent=C.from_hex(0x7C3AED), rect=(lx_b, bar_y + 3.0, 74.0, 26.0))
            lx_b += 78.0

        take_rem_w = (tx + tw - 110.0) - lx_b
        if self.selected_realization_id and self.selected_realization_id in g:
            rn = g.get(self.selected_realization_id)
            dur_s = float(rn.payload.get("duration_sec", 0.0))
            take_txt = self._trunc(f"Take: {_display_name(rn)} ({dur_s:.1f}s)", max(60.0, take_rem_w), 10.0, mono=True)
            sc.text(lx_b, bar_y + 9.0, take_txt, font_size=10.0, mono=True, color=C.from_hex(0xE2E8F0))
            pt_r = (tx + tw - 102.0, bar_y + 3.0, 94.0, 26.0)
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x38BDF8), rect=pt_r)
            if take_rem_w > 20.0:
                sc.hit_region(f"node:{rn.id}", lx_b, bar_y, take_rem_w, 32.0, capture_drag=False)
        elif take_rem_w > 80.0:
            tip_txt = self._trunc("Drag ruler: Loop selection · Right-click ruler: Marker · Click Marker: Rename/Loop", take_rem_w + 90.0, 10.0, mono=True)
            sc.text(lx_b, bar_y + 9.0, tip_txt, font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))

    # --- Mixer Console + Bottom Horizontal FX Rack Helpers & Renderer (`SPEC-017`) ---

    @staticmethod
    def _fader_local_y_to_db(ly: float, height: float) -> float:
        ratio = 1.0 - max(0.0, min(1.0, ly / max(1.0, height)))
        return round(-48.0 + ratio * 54.0, 1)  # -48 dB .. +6 dB

    @staticmethod
    def _db_to_fader_ratio(db: float) -> float:
        return max(0.0, min(1.0, (float(db) + 48.0) / 54.0))

    @staticmethod
    def _pan_local_x_to_val(lx: float, width: float) -> float:
        ratio = max(0.0, min(1.0, lx / max(1.0, width)))
        return round(-1.0 + ratio * 2.0, 2)

    def _render_mixer_editor(self, ctx: Any, vw: float, vh: float, focal: Node) -> None:
        """GPU Multi-Channel Mixing Console + Bottom Horizontal FX Rack (`SPEC-017`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        # Resolve MixBoard + active selected channel / FX chain cleanly from any mixer-family focal node
        board = self._active_mix_board()
        if focal.kind == "mix_board":
            board = focal
        elif focal.kind == "mix_channel":
            self.selected_mixer_channel_id = focal.id
            for bd in self._mix_boards():
                if focal.id in (bd.payload.get("channel_ids") or ()):
                    board = bd
                    break
        elif focal.kind == "fx_chain":
            # Select whichever channel (or master) owns this fx_chain
            for ch in g.nodes(kind="mix_channel"):
                if ch.payload.get("fx_chain_node_id") == focal.id:
                    self.selected_mixer_channel_id = ch.id
                    break
            else:
                if board is not None and board.payload.get("fx_chain_node_id") == focal.id:
                    self.selected_mixer_channel_id = "__master__"

        if board is None:
            self._render_generic_node_editor(ctx, vw, vh, focal)
            return

        ch_ids = [str(cid) for cid in (board.payload.get("channel_ids") or ()) if str(cid) in g]
        if self.selected_mixer_channel_id != "__master__" and self.selected_mixer_channel_id not in ch_ids:
            self.selected_mixer_channel_id = ch_ids[0] if ch_ids else "__master__"

        cx, cw = self._content_bounds(vw)
        # Top Mixer Toolbar
        sc.rounded_rect(cx, 84, cw, 34, corner_radius=7, fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B))
        bd_opts = [(b.id, _display_name(b)[:18]) for b in self._mix_boards()]
        bd_r = (cx + 6.0, 87.0, 184.0, 28.0)
        nb.dropdown("mix_board_sel", "Mixer", bd_opts, value=board.id, rect=bd_r)
        sc.hit_region(f"node:{board.id}", *bd_r, capture_drag=False)

        q_cnt_mx = self.render_queue_count()
        for wid, lbl, acc, rect in [
            ("btn_mix_add_ch", "+ Channel", 0x38BDF8, (cx + 196.0, 87.0, 84.0, 28.0)),
            (
                "btn_play_track",
                "⏳ Loading" if self._play_loading else ("■ Stop" if (self.is_playing and self.play_mode == "track") else "▶ Play Mix"),
                0xF59E0B if self._play_loading else (0xEF4444 if (self.is_playing and self.play_mode == "track") else 0x22C55E),
                (vw - 384.0, 87.0, 84.0, 28.0),
            ),
            (
                "btn_tr_render",
                f"✦ +Q ({q_cnt_mx})" if q_cnt_mx > 0 else "✦ Render",
                0x7C3AED if q_cnt_mx > 0 else 0xA855F7,
                (vw - 294.0, 87.0, 84.0, 28.0),
            ),
            ("btn_mix_bounce", "Bounce", 0x64748B, (vw - 204.0, 87.0, 74.0, 28.0)),
            ("btn_export_master", "⬇ Export WAV", 0x16A34A, (vw - 124.0, 87.0, 112.0, 28.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        if self._last_export_summary and cw > 760.0:
            sc.text(cx + 290.0, 95.0, self._last_export_summary[:38], font_size=9.5, mono=True, color=C.from_hex(0x4ADE80))

        # Layout split: Upper Console + Channel Inspector (~56%) + Lower Horizontal All-Param FX Rack (~42%)
        body_y = 124.0
        body_h = max(340.0, vh - body_y - 46.0)
        fx_h = max(188.0, min(220.0, body_h * 0.42))
        deck_h = max(210.0, body_h - fx_h - 8.0)

        insp_w = 272.0
        console_w = max(420.0, cw - insp_w - 8.0)
        sc.rounded_rect(cx, body_y, console_w, deck_h, corner_radius=8, fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155))

        self._mixer_channel_slots = []
        self._mixer_meter_rects = {}
        self._mixer_fader_rects = {}
        self._mixer_pan_rects = {}
        self._mixer_send_rects = {}
        self._mix_insp_sends = []

        master_w = 136.0
        strip_w = 130.0
        gap = 7.0
        avail_ch_w = console_w - master_w - 22.0
        max_ch = min(8, max(1, int(avail_ch_w // (strip_w + gap))))
        max_scroll = max(0, len(ch_ids) - max_ch)
        self._mixer_strip_scroll = max(0, min(self._mixer_strip_scroll, max_scroll))
        vis_ch_ids = ch_ids[self._mixer_strip_scroll : self._mixer_strip_scroll + max_ch]

        if max_scroll > 0:
            for wid, lbl, rect in [
                ("btn_mix_strip_prev", "‹", (cx + console_w - master_w - 56.0, body_y + 4.0, 20.0, 20.0)),
                ("btn_mix_strip_next", "›", (cx + console_w - master_w - 32.0, body_y + 4.0, 20.0, 20.0)),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(0x334155), rect=rect)

        def _draw_strip(node: Node, sx: float, sw: float, *, is_master: bool = False, slot_idx: int = -1) -> None:
            sel_key = "__master__" if is_master else node.id
            is_sel = self.selected_mixer_channel_id == sel_key
            sy = body_y + 8.0
            sh = deck_h - 16.0
            sc.rounded_rect(
                sx, sy, sw, sh, corner_radius=7.0,
                fill=C.from_hex(0x132036 if is_sel else (0x161B2E if is_master else 0x0F172A)),
                border_width=1.4 if is_sel else 1.0,
                border_color=C.from_hex(0x38BDF8 if is_sel else (0xA855F7 if is_master else 0x1E293B)),
            )
            # Strip header (left-click selects FX Rack, right-click opens NodeContextMenu!)
            hdr_h = 34.0
            raw_t = "MASTER BUS" if is_master else _display_name(node).replace("Mix: ", "")
            title = (raw_t[:13] + "…") if len(raw_t) > 14 else raw_t
            sc.text(sx + 8.0, sy + 7.0, title, font_size=11.0, bold=True, color=C.from_hex(0xE9D5FF if is_master else 0xF8FAFC))
            sub = f"LUFS {self._resolve_decimal_param(node, 'target_lufs_node_id', 'target_lufs', -14.0):.0f}" if is_master else str(node.payload.get("channel_key", ""))[:14]
            sc.text(sx + 8.0, sy + 21.0, sub, font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            sc.hit_region(f"mix_sel:{sel_key}", sx + 2, sy + 2, sw - 4, hdr_h, capture_drag=(not is_master), cursor="pointer")

            # Vertical GPU Fader + Stereo VU Meter Track
            db = self._channel_gain_db(node)
            sends_list = node.payload.get("sends") if (not is_master and isinstance(node.payload.get("sends"), list)) else []
            has_send = bool(sends_list)
            fader_y = sy + 40.0
            fader_h = max(62.0, sh - ((148.0 if has_send else 124.0) if not is_master else 86.0))
            fader_x = sx + 22.0
            fader_w = 34.0
            sc.rounded_rect(fader_x + 13.0, fader_y, 8.0, fader_h, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            # 0 dB unity tick
            zero_y = fader_y + (1.0 - self._db_to_fader_ratio(0.0)) * fader_h
            sc.rounded_rect(fader_x + 4.0, zero_y, 26.0, 1.5, fill=C.from_hex(0x475569))
            # Active fill + thumb
            ratio = self._db_to_fader_ratio(db)
            thumb_y = fader_y + (1.0 - ratio) * (fader_h - 12.0)
            sc.rounded_rect(fader_x + 14.0, thumb_y + 6.0, 6.0, max(2.0, fader_y + fader_h - (thumb_y + 6.0)), corner_radius=3.0, fill=C.from_hex(0xA855F7 if is_master else 0x0284C7))
            sc.rounded_rect(fader_x + 4.0, thumb_y, 26.0, 12.0, corner_radius=3.0, fill=C.from_hex(0xE2E8F0), border_width=1.0, border_color=C.from_hex(0x38BDF8))
            self._mixer_fader_rects[node.id] = (fader_x, fader_y, fader_w, fader_h)
            sc.hit_region(f"fader:{node.id}", fader_x, fader_y, fader_w, fader_h, capture_drag=True, cursor="pointer")

            # Live VU Meter column right beside fader
            meter_x = sx + sw - 38.0
            meter_w = 14.0
            sc.rounded_rect(meter_x, fader_y, meter_w, fader_h, corner_radius=3.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
            m_key = "__master__" if is_master else str(node.payload.get("channel_key") or node.id)
            self._mixer_meter_rects[m_key] = (meter_x, fader_y, meter_w, fader_h)

            # Right-clickable dB value pill
            db_y = fader_y + fader_h + 6.0
            gnid = str(node.payload.get("gain_node_id") or "")
            g_der = bool(gnid and gnid in g and g.get(gnid).is_derived)
            sc.rounded_rect(sx + 8.0, db_y, sw - 16.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x1E1B12 if g_der else 0x0A101E), border_width=1.0, border_color=C.from_hex(0xF59E0B if g_der else 0x1E293B))
            sc.text(sx + 16.0, db_y + 4.0, f"{'ƒ ' if g_der else ''}{db:+.1f} dB", font_size=10.0, mono=True, bold=True, color=C.from_hex(0xFBBF24 if g_der else 0x38BDF8))
            if gnid and gnid in g:
                sc.hit_region(f"node:{gnid}", sx + 8.0, db_y, sw - 16.0, 20.0, capture_drag=False, cursor="pointer")

            if not is_master:
                # Draggable Pan slider
                pan = self._channel_pan(node)
                pan_y = db_y + 25.0
                pan_x = sx + 8.0
                pan_w = sw - 16.0
                sc.rounded_rect(pan_x, pan_y, pan_w, 16.0, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x1E293B))
                sc.rounded_rect(pan_x + pan_w * 0.5 - 0.5, pan_y + 2.0, 1.0, 12.0, fill=C.from_hex(0x475569))
                px_k = pan_x + ((pan + 1.0) * 0.5) * (pan_w - 10.0)
                sc.rounded_rect(px_k, pan_y + 2.0, 10.0, 12.0, corner_radius=3.0, fill=C.from_hex(0x38BDF8))
                self._mixer_pan_rects[node.id] = (pan_x, pan_y, pan_w, 16.0)
                sc.hit_region(f"pan:{node.id}", pan_x, pan_y, pan_w, 16.0, capture_drag=True, cursor="pointer")

                # Mute / Solo buttons
                ms_y = pan_y + 21.0
                is_m = bool(node.payload.get("mute", False))
                is_s = bool(node.payload.get("solo", False))
                bw = (sw - 22.0) * 0.5
                mr = (sx + 8.0, ms_y, bw, 22.0)
                sr_r = (sx + 14.0 + bw, ms_y, bw, 22.0)
                if 0 <= slot_idx < 8:
                    nb.button(f"btn_mix_mute_{slot_idx}", "M", accent=C.from_hex(0xEF4444 if is_m else 0x334155), rect=mr)
                    nb.button(f"btn_mix_solo_{slot_idx}", "S", accent=C.from_hex(0xF59E0B if is_s else 0x334155), rect=sr_r)

                # Interactive Send level mini-bar (`SPEC-018`)
                if sends_list:
                    s0 = sends_list[0]
                    sid0 = str(s0.get("send_id", "s_room"))
                    lnid0 = str(s0.get("level_node_id") or "")
                    lvl0 = float(g.get(lnid0).as_decimal()) if (lnid0 and lnid0 in g and g.get(lnid0).kind == "decimal") else float(s0.get("level", 0.0))
                    tgt_id = str(s0.get("target_channel_id") or "")
                    tgt_lbl = _display_name(g.get(tgt_id)).replace(" (Send)", "")[:8] if tgt_id in g else "Send"
                    snd_y = ms_y + 26.0
                    snd_x = sx + 8.0
                    snd_w = sw - 16.0
                    sc.rounded_rect(snd_x, snd_y, snd_w, 16.0, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x334155))
                    fill_sw = max(2.0, (snd_w - 2.0) * max(0.0, min(1.0, lvl0)))
                    sc.rounded_rect(snd_x + 1.0, snd_y + 1.0, fill_sw, 14.0, corner_radius=3.0, fill=C(124, 58, 237, 175))
                    sc.text(snd_x + 5.0, snd_y + 2.5, f"→{tgt_lbl} {lvl0:.2f}", font_size=8.5, mono=True, color=C.from_hex(0xF8FAFC))
                    self._mixer_send_rects[(node.id, sid0)] = (snd_x, snd_y, snd_w, 16.0)
                    sc.hit_region(f"send:{node.id}:{sid0}", snd_x, snd_y, snd_w, 16.0, capture_drag=True, cursor="pointer")

        sx = cx + 8.0
        for idx, cid in enumerate(vis_ch_ids):
            self._mixer_channel_slots.append(cid)
            _draw_strip(g.get(cid), sx, strip_w, is_master=False, slot_idx=idx)
            sx += strip_w + gap

        # Pinned Master Bus strip on right of Console Deck
        _draw_strip(board, cx + console_w - master_w - 8.0, master_w, is_master=True)

        # --- Right-Side Selected Channel Inspector (`SPEC-019`: edit EVERY channel/master parameter!) ---
        ix = cx + console_w + 8.0
        iy = body_y
        sc.rounded_rect(ix, iy, insp_w, deck_h, corner_radius=8, fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x38BDF8))
        owner_node = board if self.selected_mixer_channel_id == "__master__" else (g.get(self.selected_mixer_channel_id) if self.selected_mixer_channel_id in g else board)
        is_owner_master = owner_node.kind == "mix_board"

        sc.text(
            ix + 10.0, iy + 9.0,
            "Master Bus Inspector" if is_owner_master else "Channel Inspector",
            font_size=11.5, bold=True, color=C.from_hex(0xE9D5FF if is_owner_master else 0x38BDF8),
        )
        if not is_owner_master:
            for wid, lbl, acc, rect in [
                ("btn_mix_ch_left", "<", 0x334155, (ix + insp_w - 110.0, iy + 5.0, 22.0, 22.0)),
                ("btn_mix_ch_right", ">", 0x334155, (ix + insp_w - 84.0, iy + 5.0, 22.0, 22.0)),
                ("btn_mix_del_ch", "× Del", 0xDC2626, (ix + insp_w - 58.0, iy + 5.0, 50.0, 22.0)),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        ry = iy + 34.0
        # 1. Name
        sc.text(ix + 10.0, ry + 5.0, "Name", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        nr = (ix + 54.0, ry, insp_w - 64.0, 24.0)
        nb.text_input("mix_ch_name", "", value=_display_name(owner_node), rect=nr)
        ry += 29.0

        # 2. Routing Key (channel) or Target LUFS (master)
        if is_owner_master:
            lufs_v = self._resolve_decimal_param(board, "target_lufs_node_id", "target_lufs", -14.0)
            sc.text(ix + 10.0, ry + 5.0, "LUFS", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            lr = (ix + 54.0, ry, 74.0, 24.0)
            nb.text_input("mix_master_lufs_in", "", value=f"{lufs_v:.1f}", rect=lr)
            for wid, lbl, rect in [
                ("btn_mix_lufs_dec", "−1", (ix + 134.0, ry, 34.0, 24.0)),
                ("btn_mix_lufs_inc", "+1", (ix + 172.0, ry, 34.0, 24.0)),
            ]:
                nb.button(wid, lbl, accent=C.from_hex(0x334155), rect=rect)
            ry += 29.0
        else:
            sc.text(ix + 10.0, ry + 5.0, "Key", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            kr = (ix + 54.0, ry, insp_w - 64.0, 24.0)
            nb.text_input("mix_ch_key", "", value=str(owner_node.payload.get("channel_key", "")), rect=kr)
            ry += 29.0

        # 3. Precision Gain (dB) + Unity 0 dB reset
        cur_db = self._channel_gain_db(owner_node)
        sc.text(ix + 10.0, ry + 5.0, "Gain", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
        gr = (ix + 54.0, ry, 74.0, 24.0)
        nb.text_input("mix_ch_gain_in", "", value=f"{cur_db:.1f}", rect=gr)
        sc.text(ix + 132.0, ry + 5.0, "dB", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        z_r = (ix + 154.0, ry, 44.0, 24.0)
        nb.button("btn_mix_gain_zero", "0 dB", accent=C.from_hex(0x334155), rect=z_r)
        ry += 29.0

        if not is_owner_master:
            # 4. Precision Pan + Center reset
            cur_pan = self._channel_pan(owner_node)
            sc.text(ix + 10.0, ry + 5.0, "Pan", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            pr_in = (ix + 54.0, ry, 74.0, 24.0)
            nb.text_input("mix_ch_pan_in", "", value=f"{cur_pan:.2f}", rect=pr_in)
            c_r = (ix + 154.0, ry, 44.0, 24.0)
            nb.button("btn_mix_pan_center", "Ctr", accent=C.from_hex(0x334155), rect=c_r)
            ry += 30.0

            # 5. Full Sends Routing (PRE/POST, level bar, remove + Add Send target picker)
            sc.rounded_rect(ix + 8.0, ry, insp_w - 16.0, 1.0, fill=C.from_hex(0x1E293B))
            ry += 6.0
            o_sends = owner_node.payload.get("sends") if isinstance(owner_node.payload.get("sends"), list) else []
            sc.text(ix + 10.0, ry, f"Sends ({len(o_sends)})", font_size=9.5, mono=True, bold=True, color=C.from_hex(0xC084FC))
            ry += 16.0
            for si, s_item in enumerate(o_sends[:3]):
                if ry + 22.0 > iy + deck_h - 32.0:
                    break
                sid = str(s_item.get("send_id", f"s_{si}"))
                self._mix_insp_sends.append((owner_node.id, sid))
                tgt_id = str(s_item.get("target_channel_id") or "")
                tgt_lbl = _display_name(g.get(tgt_id)).replace("Mix: ", "").replace(" (Send)", "")[:9] if tgt_id in g else tgt_id[:9]
                lnid = str(s_item.get("level_node_id") or "")
                lvl = float(g.get(lnid).as_decimal()) if (lnid and lnid in g and g.get(lnid).kind == "decimal") else float(s_item.get("level", 0.0))
                is_pre = bool(s_item.get("pre_fader", False))

                # Draggable send bar
                sb_x, sb_w = ix + 10.0, insp_w - 92.0
                sc.rounded_rect(sb_x, ry, sb_w, 20.0, corner_radius=4.0, fill=C.from_hex(0x090F1C), border_width=1.0, border_color=C.from_hex(0x334155))
                sc.rounded_rect(sb_x + 1.0, ry + 1.0, max(2.0, (sb_w - 2.0) * max(0.0, min(1.0, lvl))), 18.0, corner_radius=3.0, fill=C(124, 58, 237, 175))
                sc.text(sb_x + 5.0, ry + 4.0, f"→{tgt_lbl} {lvl:.2f}", font_size=9.0, mono=True, color=C.from_hex(0xF8FAFC))
                self._mixer_send_rects[(owner_node.id, sid)] = (sb_x, ry, sb_w, 20.0)
                sc.hit_region(f"send:{owner_node.id}:{sid}", sb_x, ry, sb_w, 20.0, capture_drag=True, cursor="pointer")

                pre_r = (sb_x + sb_w + 4.0, ry, 42.0, 20.0)
                rm_sr = (sb_x + sb_w + 50.0, ry, 24.0, 20.0)
                nb.button(f"btn_send_pre_{si}", "PRE" if is_pre else "PST", accent=C.from_hex(0x0284C7 if is_pre else 0x334155), rect=pre_r)
                nb.button(f"btn_send_rm_{si}", "×", accent=C.from_hex(0x64748B), rect=rm_sr)
                ry += 24.0

            # Add Send row at bottom of Inspector
            existing_tgts = {str(s.get("target_channel_id")) for s in o_sends}
            send_cands = [
                (cid, _display_name(g.get(cid)).replace("Mix: ", "")[:14])
                for cid in ch_ids
                if cid != owner_node.id and cid not in existing_tgts
            ]
            if send_cands:
                if not any(k == self._mix_send_target_id for k, _ in send_cands):
                    self._mix_send_target_id = send_cands[0][0]
                add_y = iy + deck_h - 30.0
                s_dd_r = (ix + 10.0, add_y, insp_w - 86.0, 24.0)
                s_btn_r = (ix + insp_w - 70.0, add_y, 60.0, 24.0)
                nb.dropdown("mix_send_target_sel", "", send_cands, value=self._mix_send_target_id, rect=s_dd_r)
                nb.button("btn_mix_add_send", "+ Send", accent=C.from_hex(0x7C3AED), rect=s_btn_r)
        else:
            sc.text(ix + 10.0, ry + 8.0, "Tip: Double-click any fader\nfor 0.0 dB or pan for Ctr.\nRight-click dB for DAG menu.", font_size=9.5, mono=True, color=C.from_hex(0x64748B))

        # --- Lower Panel: All-Parameter Reorderable Horizontal FX Rack ---
        fx_y = body_y + deck_h + 8.0
        sc.rounded_rect(cx, fx_y, cw, fx_h, corner_radius=8, fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155))
        fx_id = str(owner_node.payload.get("fx_chain_node_id") or "")
        fx_node = g.get(fx_id) if (fx_id and fx_id in g) else None
        self._fx_active_chain_id = fx_node.id if fx_node is not None else None

        fx_title = f"FX Rack · {_display_name(owner_node)} → {_display_name(fx_node)}" if fx_node is not None else f"FX Rack · {_display_name(owner_node)} (no FX chain)"
        sc.text(cx + 12, fx_y + 10, fx_title[:68], font_size=12.0, bold=True, color=C.from_hex(0x38BDF8))
        if fx_node is not None:
            sc.hit_region(f"node:{fx_node.id}", cx + 8, fx_y + 4, min(460.0, cw - 240.0), 28.0, capture_drag=False, cursor="pointer")

        if fx_node is not None:
            # Add FX dropdown (built-ins + Gestate WASM FX cartridges!) + button + Preset dropdown
            wasm_fx_carts = self._get_wasm_fx_cartridges()
            wasm_fx_by_id = {c.id: c for c in wasm_fx_carts}
            add_opts = [(k, k.upper()) for k in sorted(FX_MODULE_DEFAULTS.keys())]
            for wc in wasm_fx_carts:
                add_opts.append((f"wasm_fx:{wc.id}", f"⚡ {wc.name[:13]}"))
            if not any(k == self._fx_add_type for k, _ in add_opts):
                self._fx_add_type = add_opts[0][0]
            add_dd_r = (cx + cw - 426.0, fx_y + 6.0, 140.0, 26.0)
            add_btn_r = (cx + cw - 280.0, fx_y + 6.0, 56.0, 26.0)
            nb.dropdown("fx_add_sel", "", add_opts, value=self._fx_add_type, rect=add_dd_r)
            nb.button("btn_fx_add", "+ FX", accent=C.from_hex(0x0284C7), rect=add_btn_r)

            preset_opts = [(k, k.replace("_", " ").title()) for k in sorted(FX_ROLE_PRESETS.keys())]
            cur_preset = str(fx_node.payload.get("preset", ""))
            if cur_preset and not any(k == cur_preset for k, _ in preset_opts):
                preset_opts.insert(0, (cur_preset, cur_preset))
            pr_r = (cx + cw - 216.0, fx_y + 6.0, 204.0, 26.0)
            nb.dropdown("fx_preset_sel", "Preset", preset_opts, value=cur_preset or preset_opts[0][0], rect=pr_r)

            mods = list(fx_node.payload.get("modules") or [])
            self._fx_bar_meta.clear()
            card_y = fx_y + 38.0
            card_h = max(108.0, fx_h - 46.0)
            if not mods:
                sc.text(cx + 16, card_y + 24, "Empty FX Rack — pick a Preset or click + FX to build a signal chain.", font_size=11.0, mono=True, color=C.from_hex(0x64748B))
            else:
                max_vis = 5 if cw >= 1040.0 else 4
                max_scroll = max(0, len(mods) - max_vis)
                self._fx_rack_scroll = max(0, min(self._fx_rack_scroll, max_scroll))
                vis_start = self._fx_rack_scroll
                vis_end = min(len(mods), vis_start + max_vis)
                n_show = max(1, vis_end - vis_start)
                if len(mods) > max_vis:
                    pg_x = cx + cw - 536.0
                    nb.button("btn_fx_scroll_left", "◀", accent=C.from_hex(0x334155 if vis_start > 0 else 0x1E293B), rect=(pg_x, fx_y + 6.0, 24.0, 26.0))
                    sc.text(pg_x + 28.0, fx_y + 12.0, f"{vis_start + 1}-{vis_end}/{len(mods)}", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
                    nb.button("btn_fx_scroll_right", "▶", accent=C.from_hex(0x334155 if vis_end < len(mods) else 0x1E293B), rect=(pg_x + 76.0, fx_y + 6.0, 24.0, 26.0))
                card_w = max(172.0, min(230.0, (cw - 24.0 - (n_show - 1) * 14.0) / n_show))
                mx_c = cx + 12.0
                for slot_i, mi in enumerate(range(vis_start, vis_end)):
                    m = mods[mi]
                    mtype = str(m.get("type", "?")).lower()
                    enabled = bool(m.get("enabled", True))
                    is_wasm_fx = mtype == "wasm_fx"
                    wc_obj = wasm_fx_by_id.get(str(m.get("cartridge_id") or "")) if is_wasm_fx else None
                    card_fill = (0x1B1433 if is_wasm_fx else 0x132036) if enabled else 0x0B101D
                    card_bdr = (0xA855F7 if is_wasm_fx else 0x38BDF8) if enabled else 0x1E293B
                    sc.rounded_rect(
                        mx_c, card_y, card_w, card_h, corner_radius=6.0,
                        fill=C.from_hex(card_fill),
                        border_width=1.1,
                        border_color=C.from_hex(card_bdr),
                    )
                    hdr_txt = (f"⚡ {wc_obj.name}" if wc_obj is not None else "⚡ WASM FX") if is_wasm_fx else mtype.upper()
                    hdr_max_w = max(44.0, card_w - 130.0)
                    sc.text(
                        mx_c + 8.0, card_y + 7.0,
                        self._trunc(hdr_txt, hdr_max_w, 10.5, bold=True),
                        font_size=10.5, bold=True,
                        color=C.from_hex((0xE9D5FF if is_wasm_fx else 0xF8FAFC) if enabled else 0x64748B),
                    )
                    # Reorder (`<`/`>`), Bypass (`ON`/`BYP`), and Remove (`×`) buttons in card header
                    if mi > 0:
                        l_r = (mx_c + card_w - 122.0, card_y + 4.0, 22.0, 20.0)
                        nb.button(f"btn_fx_left_{mi}", "<", accent=C.from_hex(0x334155), rect=l_r)
                    if mi < len(mods) - 1:
                        r_r = (mx_c + card_w - 98.0, card_y + 4.0, 22.0, 20.0)
                        nb.button(f"btn_fx_right_{mi}", ">", accent=C.from_hex(0x334155), rect=r_r)
                    tog_r = (mx_c + card_w - 72.0, card_y + 4.0, 38.0, 20.0)
                    rm_r = (mx_c + card_w - 30.0, card_y + 4.0, 24.0, 20.0)
                    nb.button(f"btn_fx_tog_{mi}", "ON" if enabled else "BYP", accent=C.from_hex(0x16A34A if enabled else 0x475569), rect=tog_r)
                    nb.button(f"btn_fx_rm_{mi}", "×", accent=C.from_hex(0x64748B), rect=rm_r)

                    # Render ALL DSP parameters (up to 4 rows) with draggable GPU fill-bars + fine −/+ buttons (`SPEC-033`/`BUG-044`)
                    row_y = card_y + 28.0
                    bar_x = mx_c + 8.0
                    bar_w = max(72.0, card_w - 56.0)
                    bar_h = 17.0
                    if is_wasm_fx and wc_obj is not None:
                        knobs_d = m.get("knobs") if isinstance(m.get("knobs"), Mapping) else {}
                        for pi, k_spec in enumerate(wc_obj.knobs[:4]):
                            staged_k = (fx_node.id, mi, f"knob.{k_spec.id}")
                            val = float(self._fx_pending_edits.get(staged_k, knobs_d.get(k_spec.id, k_spec.default)))
                            lo_v, hi_v = float(k_spec.min_val), float(k_spec.max_val)
                            frac = max(0.0, min(1.0, (val - lo_v) / max(1e-6, hi_v - lo_v)))
                            sc.rounded_rect(
                                bar_x, row_y, bar_w, bar_h, corner_radius=4.0,
                                fill=C.from_hex(0x0B1020),
                                border_width=1.0,
                                border_color=C.from_hex(0x4C1D95 if enabled else 0x1E293B),
                            )
                            if frac > 0.01:
                                sc.rounded_rect(
                                    bar_x + 1.0, row_y + 1.0, max(3.0, (bar_w - 2.0) * frac), bar_h - 2.0,
                                    corner_radius=3.0,
                                    fill=C(147, 51, 234, 150 if enabled else 50),
                                )
                            sc.text(
                                bar_x + 5.0, row_y + 3.0,
                                self._trunc(f"{k_spec.label} {val:g}", bar_w - 10.0, 9.5, mono=True),
                                font_size=9.5, mono=True, color=C.from_hex(0xF5F3FF if enabled else 0x64748B),
                            )
                            self._fx_bar_meta[(mi, pi)] = (fx_node.id, f"knob.{k_spec.id}", lo_v, hi_v, float(k_spec.step), bar_w)
                            sc.hit_region(f"fx_bar:{mi}:{pi}", bar_x, row_y, bar_w, bar_h, capture_drag=True, cursor="ew-resize")
                            dec_r = (mx_c + card_w - 42.0, row_y, 17.0, bar_h)
                            inc_r = (mx_c + card_w - 23.0, row_y, 17.0, bar_h)
                            nb.button(f"btn_fx_dec_{mi}_{pi}", "−", accent=C.from_hex(0x3B2A54), rect=dec_r)
                            nb.button(f"btn_fx_inc_{mi}_{pi}", "+", accent=C.from_hex(0x3B2A54), rect=inc_r)
                            row_y += 20.0
                        if wasm_fx_carts and row_y + 20.0 <= card_y + card_h - 2.0:
                            sw_opts = [(c.id, c.name[:16]) for c in wasm_fx_carts]
                            nb.dropdown(
                                f"fx_wasm_cart_{mi}", "", sw_opts, value=wc_obj.id,
                                rect=(mx_c + 8.0, card_y + card_h - 23.0, card_w - 16.0, 19.0),
                            )
                    else:
                        specs = FX_MODULE_PARAMS.get(mtype) or []
                        for pi, (pkey, slbl, unit, step, lo, hi) in enumerate(specs[:4]):
                            staged_k = (fx_node.id, mi, pkey)
                            val = float(self._fx_pending_edits.get(staged_k, m.get(pkey, 0.0)))
                            lo_v, hi_v = float(lo), float(hi)
                            frac = max(0.0, min(1.0, (val - lo_v) / max(1e-6, hi_v - lo_v)))
                            sc.rounded_rect(
                                bar_x, row_y, bar_w, bar_h, corner_radius=4.0,
                                fill=C.from_hex(0x0B1220),
                                border_width=1.0,
                                border_color=C.from_hex(0x1E3A5F if enabled else 0x1E293B),
                            )
                            if frac > 0.01:
                                sc.rounded_rect(
                                    bar_x + 1.0, row_y + 1.0, max(3.0, (bar_w - 2.0) * frac), bar_h - 2.0,
                                    corner_radius=3.0,
                                    fill=C(14, 165, 233, 130 if enabled else 45),
                                )
                            sc.text(
                                bar_x + 5.0, row_y + 3.0,
                                self._trunc(f"{slbl} {val:g}{unit}", bar_w - 10.0, 9.5, mono=True),
                                font_size=9.5, mono=True, color=C.from_hex(0xF1F5F9 if enabled else 0x64748B),
                            )
                            self._fx_bar_meta[(mi, pi)] = (fx_node.id, pkey, lo_v, hi_v, float(step), bar_w)
                            sc.hit_region(f"fx_bar:{mi}:{pi}", bar_x, row_y, bar_w, bar_h, capture_drag=True, cursor="ew-resize")
                            dec_r = (mx_c + card_w - 42.0, row_y, 17.0, bar_h)
                            inc_r = (mx_c + card_w - 23.0, row_y, 17.0, bar_h)
                            nb.button(f"btn_fx_dec_{mi}_{pi}", "−", accent=C.from_hex(0x334155), rect=dec_r)
                            nb.button(f"btn_fx_inc_{mi}_{pi}", "+", accent=C.from_hex(0x334155), rect=inc_r)
                            row_y += 21.0

                        if mtype == "comp" and row_y + 20.0 <= card_y + card_h - 2.0:
                            sc_id = str(m.get("sidechain_node_id") or "")
                            sc_lbl = _display_name(g.get(sc_id)).replace("Mix: ", "")[:10] if (sc_id and sc_id in g) else "None"
                            sc_r = (mx_c + 8.0, card_y + card_h - 23.0, card_w - 16.0, 19.0)
                            nb.button(f"btn_fx_sc_{mi}", f"SC: {sc_lbl}", accent=C.from_hex(0x7C3AED if sc_id else 0x1E293B), rect=sc_r)

                    if slot_i < n_show - 1:
                        sc.text(mx_c + card_w + 3.0, card_y + card_h * 0.45, "→", font_size=11.5, color=C.from_hex(0x475569))
                    mx_c += card_w + 16.0

    def _render_generic_node_editor(self, ctx: Any, vw: float, vh: float, node: Node) -> None:
        """Clean Revolver summary editor for `track` / `mix_board` / `mix_channel` / `fx_chain` / `curve`."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        px, py, pw, ph = cx, 84.0, cw, vh - 128.0
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(px + 18, py + 16, f"{node.kind.replace('_', ' ').title()} · {_display_name(node)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {node.id} · Hash: {node.content_hash[:12]} · {'mutable' if node.is_editable else 'derived'}",
            font_size=11.0, mono=True, color=C.from_hex(0x94A3B8),
        )
        menu_r = (px + 18.0, py + 76.0, 160.0, 28.0)
        nb.button("btn_insp_ctx_menu", "⋮ Node Actions Menu", accent=C.from_hex(0x818CF8), rect=menu_r)

        y = py + 122.0
        deps = list(g.upstream(node.id, recursive=False, include_structural=True))
        if deps:
            sc.text(px + 18, y, "Referenced Child / Upstream Nodes (click to focus):", font_size=11.5, bold=True, color=C.from_hex(0xCBD5E1))
            y += 24.0
            for uid in deps[:8]:
                if uid not in g:
                    continue
                un = g.get(uid)
                rr = (px + 18.0, y, min(520.0, pw - 36.0), 28.0)
                sc.rounded_rect(*rr, corner_radius=5, fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155))
                sc.text(px + 28, y + 7, f"{_display_name(un)} ({un.kind} · {un.id})", font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0))
                sc.hit_region(f"crumb:{un.id}", *rr, capture_drag=False, cursor="pointer")
                y += 34.0

    def _resolve_step_lane_mode(self, phrase: Node | None, voice: Node | None) -> str:
        if self.step_lane_mode in ("kit", "scale"):
            return self.step_lane_mode
        if voice is not None and str(voice.payload.get("engine_id", "")) == "wasm_synth":
            cart = self._active_wasm_cartridge(voice)
            if cart is not None and cart.drum_map:
                return "kit"
        if phrase is not None:
            notes = list(phrase.payload.get("notes") or ())
            if notes:
                drum_hits = sum(1 for n in notes if 35 <= int(n.get("pitch", 60)) <= 54)
                if drum_hits * 2 >= len(notes):
                    return "kit"
        return "scale"

    def _step_sequencer_lanes(self, phrase: Node | None, voice: Node | None) -> list[tuple[int, str, int]]:
        """Return 8 `(midi_pitch, label, accent_hex)` lanes top-to-bottom for the Step Sequencer."""
        mode = self._resolve_step_lane_mode(phrase, voice)
        if mode == "kit":
            dm: dict[int, str] = {}
            if voice is not None and str(voice.payload.get("engine_id", "")) == "wasm_synth":
                cart = self._active_wasm_cartridge(voice)
                if cart is not None:
                    dm = cart.drum_map
            base_kit = [
                (49, "Crash", 0xF59E0B),
                (46, "Open Hat", 0xFBBF24),
                (42, "Closed Hat", 0xFDE047),
                (45, "Mid Tom", 0x38BDF8),
                (39, "Clap", 0xEC4899),
                (37, "Rim", 0xA855F7),
                (38, "Snare", 0xF97316),
                (36, "Kick", 0xEF4444),
            ]
            return [(p, dm.get(p, lbl), col) for p, lbl, col in base_kit]

        key_str = self._get_key()
        try:
            root_pc, mode_name = parse_key_signature(key_str)
        except Exception:
            root_pc, mode_name = 0, "major"
        ivs = SCALE_INTERVALS.get(mode_name, SCALE_INTERVALS["major"])
        base_midi = 12 * (self.step_scale_octave + 1) + root_pc
        pitches = [min(108, max(24, base_midi + iv)) for iv in ivs] + [min(108, max(24, base_midi + 12))]
        palette = [0x38BDF8, 0x0EA5E9, 0x818CF8, 0xA855F7, 0x22C55E, 0x14B8A6, 0xF59E0B, 0x38BDF8]
        lanes = [(p, f"{midi_name(p)}", palette[i % len(palette)]) for i, p in enumerate(pitches)]
        lanes.reverse()  # Highest pitch on top, matching Piano Roll
        return lanes

    def _render_score_editor(self, ctx: Any, vw: float, vh: float, score: Node) -> None:
        """Dedicated Gesso GPU Multi-Stave Partituuri (`score`) Editor (`SPEC-032`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        cx, cw = self._content_bounds(vw)
        compact = cw < 1100.0

        # 1. Score Toolbar
        sc.rounded_rect(
            cx, 84.0, cw, 34.0, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        score_opts = [
            (s.id, self._trunc(_display_name(s), 130.0, 10.5))
            for s in self._scores()
        ]
        s_sel_w = 138.0 if compact else 170.0
        s_ren_w = 96.0 if compact else 124.0
        s_sel_r = (cx + 6.0, 87.0, s_sel_w, 28.0)
        nb.dropdown("score_ed_sel", "Score", score_opts, value=score.id, rect=s_sel_r)
        sc.hit_region(f"node:{score.id}", *s_sel_r, capture_drag=False)

        s_ren_r = (s_sel_r[0] + s_sel_w + 5.0, 87.0, s_ren_w, 28.0)
        nb.text_input("score_rename", "", value=_display_name(score), placeholder="Score name...", rect=s_ren_r)

        bx = s_ren_r[0] + s_ren_w + 5.0
        nb.button("btn_new_score", "+ Score", accent=C.from_hex(0x38BDF8), rect=(bx, 87.0, 62.0, 28.0))
        bx += 67.0

        sc_key = str(score.payload.get("key") or "")
        key_opts = list(SCORE_KEY_OPTIONS)
        if sc_key and not any(k == sc_key for k, _ in key_opts):
            key_opts.insert(1, (sc_key, sc_key[:8]))
        nb.dropdown("score_key_sel", "", key_opts, value=sc_key, rect=(bx, 87.0, 74.0, 28.0))
        bx += 79.0

        sc_ts = self._score_time_sig(score)
        ts_opts = [(t, t) for t in TIME_SIG_PRESETS]
        if sc_ts not in TIME_SIG_PRESETS:
            ts_opts.insert(0, (sc_ts, sc_ts))
        nb.dropdown("score_meter_sel", "", ts_opts, value=sc_ts, rect=(bx, 87.0, 56.0, 28.0))
        bx += 61.0

        sc_bars = int(round(float(Decimal(str(score.payload.get("length_bars", 4))))))
        nb.button("btn_sc_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(bx, 87.0, 26.0, 28.0))
        sc.text(bx + 30.0, 95.0, f"{sc_bars}b", font_size=10.5, mono=True, bold=True, color=C.from_hex(0xE2E8F0))
        nb.button("btn_sc_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(bx + 54.0, 87.0, 26.0, 28.0))
        bx += 85.0

        nb.dropdown("score_dur_sel", "", SCORE_DUR_OPTIONS, value=f"{self.score_note_dur}", rect=(bx, 87.0, 56.0, 28.0))
        bx += 60.0
        nb.button(
            "btn_sc_dot",
            "·",
            accent=C.from_hex(0x0284C7 if self.score_note_dotted else 0x334155),
            rect=(bx, 87.0, 24.0, 28.0),
        )

        # Right-aligned playback & Score -> Track buttons (indicate stale existing derived Track!)
        is_sc_play = self.is_playing and self.play_mode == "score"
        nb.button(
            "btn_play_score",
            "■ Stop" if is_sc_play else "▶ Score",
            accent=C.from_hex(0xEF4444 if is_sc_play else 0x22C55E),
            rect=(cx + cw - 186.0, 87.0, 78.0, 28.0),
        )
        linked_tr = next(
            (
                t for t in g.nodes(kind="track")
                if t.is_derived
                and getattr(t.origin, "command", "") == "score.to_track"
                and getattr(t.origin, "inputs", {}).get("score") == (score.id,)
            ),
            None,
        )
        sc_q_cnt = self.render_queue_count()
        linked_rendering = False
        if linked_tr is not None:
            for cl in linked_tr.payload.get("clips") or ():
                cid_s = str(cl.get("source_node_id") or cl.get("realization_id") or "")
                if cid_s and self.render_node_status(cid_s) is not None:
                    linked_rendering = True
                    break
        if linked_rendering or sc_q_cnt > 0:
            tr_btn_lbl, tr_btn_col = f"◌ Queue ({sc_q_cnt})", 0x7C3AED
        elif linked_tr is not None and g.is_stale(linked_tr.id):
            tr_btn_lbl, tr_btn_col = "↻ Sync Track", 0xD97706
        elif linked_tr is not None:
            tr_btn_lbl, tr_btn_col = "✓ Track", 0x0284C7
        else:
            tr_btn_lbl, tr_btn_col = "✦ → Track", 0xA855F7
        nb.button(
            "btn_score_to_track",
            tr_btn_lbl,
            accent=C.from_hex(tr_btn_col),
            rect=(cx + cw - 102.0, 87.0, 96.0, 28.0),
        )

        # 2. Selected Staff Inspector Bar (`y = 122..156`)
        staves = list(score.payload.get("staves") or [])
        if staves and (
            not self._sc_selected_staff_id
            or not any(str(s.get("staff_id")) == self._sc_selected_staff_id for s in staves)
        ):
            self._sc_selected_staff_id = str(staves[0]["staff_id"])
        elif not staves:
            self._sc_selected_staff_id = None
        sel_st = next((s for s in staves if str(s.get("staff_id")) == self._sc_selected_staff_id), None)

        iy = 122.0
        ih = 34.0
        sc.rounded_rect(
            cx, iy, cw, ih, corner_radius=7,
            fill=C.from_hex(0x0D1526), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        nb.button("btn_sc_add_staff", "+ Staff", accent=C.from_hex(0x0EA5E9), rect=(cx + 6.0, iy + 3.0, 64.0, 28.0))

        ix = cx + 76.0
        if sel_st is not None:
            ph_opts = [(p.id, self._trunc(_display_name(p), 120.0, 10.5)) for p in self._phrases()]
            vc_opts = [("", "(Guide)")] + [(v.id, self._trunc(_display_name(v), 120.0, 10.5)) for v in self._voices()]
            ch_val = str(sel_st.get("channel") or "").strip()
            ch_opts = self._score_mixer_channel_options(ch_val)
            pw_sel = 136.0 if compact else 164.0
            vw_sel = 136.0 if compact else 164.0
            cw_sel = 112.0 if compact else 132.0
            nb.dropdown("sc_staff_phrase_sel", "Phrase", ph_opts, value=str(sel_st.get("phrase_id", "")), rect=(ix, iy + 3.0, pw_sel, 28.0))
            ix += pw_sel + 5.0
            nb.dropdown("sc_staff_voice_sel", "Voice", vc_opts, value=str(sel_st.get("voice_id", "")), rect=(ix, iy + 3.0, vw_sel, 28.0))
            ix += vw_sel + 5.0
            nb.dropdown("sc_staff_clef_sel", "Clef", SCORE_CLEF_OPTIONS, value=str(sel_st.get("clef", "auto")), rect=(ix, iy + 3.0, 88.0, 28.0))
            ix += 93.0
            nb.dropdown("sc_staff_channel_sel", "Ch", ch_opts, value=ch_val, rect=(ix, iy + 3.0, cw_sel, 28.0))
            ix += cw_sel + 5.0
            pid_sel = str(sel_st.get("phrase_id", ""))
            if pid_sel in g and g.get(pid_sel).is_derived:
                nb.button("btn_sc_thaw_staff", "Thaw ƒ", accent=C.from_hex(0xF59E0B), rect=(ix, iy + 3.0, 62.0, 28.0))
        else:
            sc.text(ix + 6.0, iy + 10.0, "No staves yet — click + Staff to add a Phrase + Voice", font_size=11.0, color=C.from_hex(0x94A3B8))

        # Zoom controls on right edge of Inspector bar
        sc.text(cx + cw - 118.0, iy + 10.0, f"{self.sc_px_per_beat:.0f}px", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.button("btn_sc_zoom_out", "−", accent=C.from_hex(0x475569), rect=(cx + cw - 74.0, iy + 3.0, 32.0, 28.0))
        nb.button("btn_sc_zoom_in", "+", accent=C.from_hex(0x475569), rect=(cx + cw - 38.0, iy + 3.0, 32.0, 28.0))

        # 3. Multi-Stave Vertically Beat-Aligned Engraving Canvas
        sy = iy + ih + 6.0
        sh = max(220.0, vh - sy - 42.0)
        self._sc_rect = (cx, sy, cw, sh)
        sc.rounded_rect(
            cx, sy, cw, sh, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155),
        )

        eff_key = self._score_key(score)
        total_beats = self._score_total_beats(score)
        bpb = beats_per_bar(sc_ts)
        total_bars = max(1, int(math.ceil(total_beats / max(0.25, bpb))))
        line_gap = 8.5

        # Pre-engrave every staff so we know shared header width & total vertical height
        pre_items: list[dict[str, Any]] = []
        shared_header_w = 72.0
        palette = [0x38BDF8, 0xA855F7, 0x22C55E, 0xF59E0B, 0xEC4899, 0x14B8A6]

        for idx, st in enumerate(staves):
            pid = str(st.get("phrase_id", ""))
            vid = str(st.get("voice_id", ""))
            pnode = g.get(pid) if (pid in g and g.get(pid).kind == "phrase") else None
            vnode = g.get(vid) if (vid in g and g.get(vid).kind == "voice") else None
            p_notes = list(pnode.payload.get("notes") or []) if pnode else []
            lyr_txt = self._phrase_lyrics(pnode) if pnode else ""
            syls = syllabify_text(lyr_txt) if lyr_txt.strip() else None
            eng = engrave_phrase_to_measures(
                p_notes,
                length_bars=float(total_bars),
                time_sig=sc_ts,
                key=eff_key,
                clef=str(st.get("clef", "auto")),
                voice_payload=(vnode.payload if vnode else None),
                syllables=syls,
                rhythm_grid=(pnode.metadata.get("rhythm_grid") if pnode is not None else None),
            )
            shared_header_w = max(shared_header_w, compute_staff_header_width(eng, line_gap))
            has_lyr = bool(syls)
            row_h = max(92.0, recommended_staff_height(eng.clef, line_gap, has_lyrics=has_lyr))
            pre_items.append(
                {
                    "idx": idx,
                    "staff": st,
                    "phrase": pnode,
                    "voice": vnode,
                    "engraved": eng,
                    "height": row_h,
                    "color": palette[idx % len(palette)],
                }
            )

        self._sc_content_h = sum(it["height"] for it in pre_items) + 12.0
        vis_h = max(80.0, sh - SC_HSCROLL_H)
        self._set_sc_scroll_y(self.sc_scroll_y)
        need_vscroll = self._sc_content_h > vis_h + 1.0
        vscroll_w = SC_VSCROLL_W if need_vscroll else 0.0
        staff_area_x = cx + SC_RAIL_W
        staff_area_w = max(140.0, cw - SC_RAIL_W - vscroll_w)
        self._sc_shared_measure_x0 = staff_area_x + shared_header_w
        self._sc_shared_measure_w = max(60.0, staff_area_w - shared_header_w)
        self._set_sc_left_beat(self.sc_left_beat)

        self._sc_staff_renders = []

        # Clip scrollable multi-stave viewport
        sc.push_clip(cx + 1.0, sy + 1.0, cw - 2.0 - vscroll_w, vis_h - 2.0)
        cur_y = sy + 4.0 - self.sc_scroll_y
        first_visible_top: float | None = None
        last_visible_bot: float | None = None

        for it in pre_items:
            row_h = float(it["height"])
            row_top = cur_y
            row_bot = cur_y + row_h
            cur_y = row_bot

            if row_bot < sy or row_top > sy + vis_h:
                continue

            st = it["staff"]
            sid = str(st["staff_id"])
            pnode: Node | None = it["phrase"]
            vnode: Node | None = it["voice"]
            eng: EngravedStaff = it["engraved"]
            is_sel = sid == self._sc_selected_staff_id
            is_der = pnode is not None and pnode.is_derived
            is_muted = bool(st.get("mute"))
            is_solo = bool(st.get("solo"))

            # Left Staff Rail Card (`cx .. cx + SC_RAIL_W`)
            rail_fill = 0x132038 if is_sel else 0x0E1627
            rail_bdr = 0x38BDF8 if is_sel else 0x1E293B
            sc.rounded_rect(
                cx + 3.0, row_top + 2.0, SC_RAIL_W - 6.0, row_h - 4.0, corner_radius=6.0,
                fill=C.from_hex(rail_fill), border_width=1.2 if is_sel else 0.8, border_color=C.from_hex(rail_bdr),
            )
            sc.rounded_rect(cx + 5.0, row_top + 6.0, 4.0, max(12.0, row_h - 12.0), corner_radius=2.0, fill=C.from_hex(it["color"]))

            lbl_raw = str(st.get("label") or "").strip() or (
                _display_name(vnode) if vnode else (_display_name(pnode) if pnode else sid)
            )
            pre_lbl = ("ƒ " if is_der else "") + lbl_raw
            sc.text(
                cx + 14.0, row_top + 8.0,
                self._trunc(pre_lbl, SC_RAIL_W - 26.0, 11.0, bold=True),
                font_size=11.0, bold=True, color=C.from_hex(0xFBBF24 if is_der else 0xF8FAFC),
            )
            sub_p = _display_name(pnode) if pnode else "?"
            sub_v = _display_name(vnode) if vnode else "Guide"
            ch_disp = str(st.get("channel") or "").strip() or "auto"
            sc.text(
                cx + 14.0, row_top + 24.0,
                self._trunc(f"{sub_p} → {sub_v}", SC_RAIL_W - 24.0, 9.5, mono=True),
                font_size=9.5, mono=True, color=C.from_hex(0x94A3B8),
            )
            sc.text(
                cx + 14.0, row_top + 68.0,
                self._trunc(f"Mix Ch: {ch_disp}", SC_RAIL_W - 24.0, 9.0, mono=True),
                font_size=9.0, mono=True, color=C.from_hex(0x38BDF8 if ch_disp != "auto" else 0x64748B),
            )

            # Rail row hit region (below title, above micro buttons)
            sc.hit_region(f"sc_staff_row:{sid}", cx + 3.0, row_top + 2.0, SC_RAIL_W - 6.0, 40.0, capture_drag=False, cursor="pointer")

            # Compact Staff Controls: Clef pill + M / S / ↑ / ↓ / ✎ / ×
            ctrl_y = row_top + 44.0
            clef_short = {"treble": "Tr", "bass": "Bs", "grand": "Gr", "percussion": "Pc"}.get(eng.clef, "Tr")
            sc.rounded_rect(cx + 14.0, ctrl_y, 24.0, 20.0, corner_radius=4.0, fill=C.from_hex(0x1E293B))
            sc.text(cx + 18.0, ctrl_y + 4.0, clef_short, font_size=9.5, mono=True, bold=True, color=C.from_hex(0xCBD5E1))

            micro_btns = [
                (f"sc_staff_mute:{sid}", "M", 0xDC2626 if is_muted else 0x1E293B, 0xF8FAFC if is_muted else 0x94A3B8, 22.0),
                (f"sc_staff_solo:{sid}", "S", 0xD97706 if is_solo else 0x1E293B, 0xF8FAFC if is_solo else 0x94A3B8, 22.0),
                (f"sc_staff_up:{sid}", "↑", 0x1E293B, 0xCBD5E1, 20.0),
                (f"sc_staff_down:{sid}", "↓", 0x1E293B, 0xCBD5E1, 20.0),
                (f"sc_staff_open:{sid}", "✎", 0x1E293B, 0x38BDF8, 22.0),
                (f"sc_staff_del:{sid}", "×", 0x1E293B, 0xF87171, 20.0),
            ]
            mbx = cx + 42.0
            for mrid, mlbl, mbg, mfg, mw_b in micro_btns:
                sc.rounded_rect(mbx, ctrl_y, mw_b, 20.0, corner_radius=4.0, fill=C.from_hex(mbg), border_width=0.6, border_color=C.from_hex(0x334155))
                sc.text(mbx + 6.0, ctrl_y + 4.0, mlbl, font_size=10.0, mono=True, bold=True, color=C.from_hex(mfg))
                sc.hit_region(mrid, mbx, ctrl_y, mw_b, 20.0, capture_drag=False, cursor="pointer")
                mbx += mw_b + 3.0

            # Right Engraved Staff
            sout = draw_engraved_staff(
                sc,
                C,
                eng,
                staff_area_x,
                row_top,
                staff_area_w,
                row_h,
                left_beat=self.sc_left_beat,
                px_per_beat=self.sc_px_per_beat,
                line_gap=line_gap,
                selected_note_indices=(self.selected_note_indices if is_sel else ()),
                is_derived=is_der,
                phrase_id=(pnode.id if pnode else ""),
                staff_id=sid,
                show_bar_numbers=(it["idx"] == 0),
                header_w_override=shared_header_w,
                accent_hex=(0x64748B if is_muted else 0xF8FAFC),
            )
            # Subtle horizontal divider between staves
            sc.rounded_rect(cx + 4.0, row_bot - 1.0, cw - 8.0 - vscroll_w, 1.0, fill=C.from_hex(0x162033))

            if first_visible_top is None and sout.sub_staves:
                first_visible_top = sout.sub_staves[0].step_to_y(8)
            if sout.sub_staves:
                last_visible_bot = sout.sub_staves[-1].step_to_y(0)

            self._sc_staff_renders.append(
                {
                    "staff_id": sid,
                    "phrase_id": (pnode.id if pnode else ""),
                    "engraved": eng,
                    "out": sout,
                    "top_y": row_top,
                    "height": row_h,
                    "editable": bool(pnode and pnode.is_editable),
                }
            )

        # Continuous vertical system barlines connecting all visible staves!
        if len(pre_items) >= 2 and first_visible_top is not None and last_visible_bot is not None:
            sys_h = max(1.0, last_visible_bot - first_visible_top)
            # Left system brace bar
            sc.rounded_rect(staff_area_x + 7.5, first_visible_top, 2.2, sys_h, fill=C.from_hex(0x94A3B8))
            sc.push_clip(self._sc_shared_measure_x0, sy, self._sc_shared_measure_w, vis_h)
            for b_i in range(1, total_bars):
                bx_bar = self._sc_shared_measure_x0 + (b_i * bpb - self.sc_left_beat) * self.sc_px_per_beat
                if self._sc_shared_measure_x0 <= bx_bar <= self._sc_shared_measure_x0 + self._sc_shared_measure_w:
                    sc.rounded_rect(bx_bar - 0.5, first_visible_top, 1.0, sys_h, fill=C.from_hex(0x334155))
            sc.pop_clip()

        sc.pop_clip()

        # Interactive hit region over the multi-stave notation area
        sc.hit_region(
            "score_canvas",
            staff_area_x, sy, staff_area_w, vis_h,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

        # Horizontal scrollbar (`score_hscroll`)
        hs_y = sy + sh - SC_HSCROLL_H
        sc.rounded_rect(self._sc_shared_measure_x0, hs_y, self._sc_shared_measure_w, SC_HSCROLL_H, fill=C.from_hex(0x0A101E))
        vis_b = max(1.0, self._sc_shared_measure_w / max(8.0, self.sc_px_per_beat))
        max_l = max(0.0, total_beats - vis_b + 1.0)
        frac_w = min(1.0, vis_b / max(1.0, total_beats + 1.0))
        thumb_w = max(32.0, self._sc_shared_measure_w * frac_w)
        thumb_x = self._sc_shared_measure_x0 + (
            (self.sc_left_beat / max_l) * max(0.0, self._sc_shared_measure_w - thumb_w) if max_l > 1e-4 else 0.0
        )
        sc.rounded_rect(thumb_x, hs_y + 2.0, thumb_w, SC_HSCROLL_H - 4.0, corner_radius=4.0, fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155))
        sc.hit_region("score_hscroll", self._sc_shared_measure_x0, hs_y, self._sc_shared_measure_w, SC_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Vertical scrollbar (`score_vscroll`) when staves overflow
        if need_vscroll:
            vs_x = cx + cw - SC_VSCROLL_W
            sc.rounded_rect(vs_x, sy, SC_VSCROLL_W, vis_h, fill=C.from_hex(0x0A101E))
            th_v = max(28.0, vis_h * (vis_h / max(1.0, self._sc_content_h)))
            ty_v = sy + (self.sc_scroll_y / max(1.0, self._sc_max_scroll_y())) * max(0.0, vis_h - th_v)
            sc.rounded_rect(vs_x + 2.0, ty_v, SC_VSCROLL_W - 4.0, th_v, corner_radius=3.0, fill=C.from_hex(0x38BDF8))
            sc.hit_region("score_vscroll", vs_x, sy, SC_VSCROLL_W, vis_h, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Footer hint
        sc.text(
            cx + 10.0, sy + sh + 6.0,
            f"Partituuri ({len(staves)} staves · {eff_key} · {sc_ts})  ·  Click staff: Add/Select/Drag note  ·  Right-click: Delete/Menu  ·  Space: Polyphonic Preview",
            font_size=10.0, mono=True, color=C.from_hex(0x64748B),
        )

    def _render_phrase_score_body(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        voice: Node | None,
        notes: list[dict[str, Any]],
        length_bars: float,
        lyrics_text: str,
    ) -> None:
        """Render the Sheet Music Notation view inside single-Phrase Editor (`Piano | Steps | Score`, `SPEC-032`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        # Header controls for Score view (Clef, Duration, Dotted, Bars, Zoom)
        nb.dropdown(
            "phrase_score_clef_sel", "", SCORE_CLEF_OPTIONS, value=self.phrase_score_clef,
            rect=(px + pw - 344.0, py + 3.0, 68.0, 22.0),
        )
        nb.dropdown(
            "phrase_score_dur_sel", "", SCORE_DUR_OPTIONS, value=f"{self.score_note_dur}",
            rect=(px + pw - 272.0, py + 3.0, 52.0, 22.0),
        )
        nb.button(
            "btn_phrase_score_dot", "·",
            accent=C.from_hex(0x0284C7 if self.score_note_dotted else 0x334155),
            rect=(px + pw - 216.0, py + 3.0, 22.0, 22.0),
        )
        nb.button("btn_pr_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(px + pw - 190.0, py + 3.0, 26.0, 22.0))
        nb.button("btn_pr_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(px + pw - 160.0, py + 3.0, 26.0, 22.0))
        nb.button("btn_pr_zoom_out", "−", accent=C.from_hex(0x475569), rect=(px + pw - 128.0, py + 3.0, 34.0, 22.0))
        nb.button("btn_pr_zoom_in", "+", accent=C.from_hex(0x475569), rect=(px + pw - 90.0, py + 3.0, 34.0, 22.0))
        sc.text(px + pw - 50.0, py + 7.0, f"{self.pr_px_per_beat:.0f}px", font_size=10.0, mono=True, color=C.from_hex(0x94A3B8))

        ts = self._phrase_time_sig(phrase)
        key_str = self._get_key()
        syls = syllabify_text(lyrics_text) if lyrics_text.strip() else None
        eng = engrave_phrase_to_measures(
            notes,
            length_bars=length_bars,
            time_sig=ts,
            key=key_str,
            clef=self.phrase_score_clef,
            voice_payload=(voice.payload if voice else None),
            syllables=syls,
            rhythm_grid=(phrase.metadata.get("rhythm_grid") if phrase is not None else None),
        )
        self._phrase_score_engraved = eng

        footer_h = 20.0
        body_y = py + PR_HEADER_H
        body_h = max(140.0, ph - PR_HEADER_H - PR_HSCROLL_H - footer_h)
        line_gap = 10.5 if eng.clef != "grand" else 9.0
        px_beat = max(36.0, self.pr_px_per_beat * 1.15)
        self._set_pr_left_beat(self.pr_left_beat)

        sout = draw_engraved_staff(
            sc,
            C,
            eng,
            px + 1.0,
            body_y,
            pw - 2.0,
            body_h,
            left_beat=self.pr_left_beat,
            px_per_beat=px_beat,
            line_gap=line_gap,
            selected_note_indices=self.selected_note_indices,
            is_derived=bool(phrase is not None and phrase.is_derived),
            phrase_id=(phrase.id if phrase else ""),
            show_bar_numbers=True,
        )
        self._phrase_score_out = sout

        sc.hit_region(
            "phrase_score_canvas",
            px + 1.0, body_y, pw - 2.0, body_h,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

        # Horizontal scrollbar (`piano_roll_hscroll`)
        hs_y = body_y + body_h
        total_b = max(1.0, eng.total_beats)
        vis_b = max(1.0, sout.measure_w / max(8.0, px_beat))
        max_l = max(0.0, total_b - vis_b + 1.0)
        sc.rounded_rect(sout.measure_x0, hs_y, sout.measure_w, PR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        frac_w = min(1.0, vis_b / max(1.0, total_b + 1.0))
        tw = max(30.0, sout.measure_w * frac_w)
        tx = sout.measure_x0 + ((self.pr_left_beat / max_l) * max(0.0, sout.measure_w - tw) if max_l > 1e-4 else 0.0)
        sc.rounded_rect(tx, hs_y + 2.0, tw, PR_HSCROLL_H - 4.0, corner_radius=4.0, fill=C.from_hex(0x38BDF8 if max_l > 1e-4 else 0x334155))
        sc.hit_region("piano_roll_hscroll", sout.measure_x0, hs_y, sout.measure_w, PR_HSCROLL_H, capture_drag=True, capture_wheel=True, cursor="pointer")

        # Footer hint
        sc.text(
            px + 10.0, hs_y + PR_HSCROLL_H + 3.0,
            self._trunc(
                f"Score ({eng.clef} · {key_str} · {ts})  ·  Click: Add/Select  ·  Drag: Move  ·  R-Click: Delete",
                pw - 20.0, 9.5, mono=True,
            ),
            font_size=9.5, mono=True, color=C.from_hex(0x64748B),
        )

    def _render_step_sequencer_body(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        voice: Node | None,
        notes: list[dict[str, Any]],
        length_bars: float,
    ) -> None:
        """Render the 16-step pad matrix over canonical `phrase` notes (`SPEC-022` / `WRK-015`)."""
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        max_bars = max(1, int(math.ceil(length_bars)))
        self.step_bar_idx = max(0, min(max_bars - 1, self.step_bar_idx))
        eff_mode = self._resolve_step_lane_mode(phrase, voice)
        lanes = self._step_sequencer_lanes(phrase, voice)

        # Header controls for Steps view
        nb.segmented_tabs(
            "step_lane_tabs",
            [("kit", "Kit"), ("scale", "Scale")],
            value=eff_mode,
            rect=(px + pw - 318.0, py + 3.0, 96.0, 22.0),
        )
        if eff_mode == "scale":
            nb.button("btn_step_oct_down", "-8", accent=C.from_hex(0x475569), rect=(px + pw - 216.0, py + 3.0, 26.0, 22.0))
            nb.button("btn_step_oct_up", "+8", accent=C.from_hex(0x475569), rect=(px + pw - 186.0, py + 3.0, 26.0, 22.0))
        nb.button("btn_step_bar_prev", "<", accent=C.from_hex(0x334155), rect=(px + pw - 152.0, py + 3.0, 22.0, 22.0))
        sc.text(
            px + pw - 126.0, py + 8.0,
            f"B{self.step_bar_idx + 1}/{max_bars}",
            font_size=10.5, mono=True, bold=True, color=C.from_hex(0x38BDF8),
        )
        nb.button("btn_step_bar_next", ">", accent=C.from_hex(0x334155), rect=(px + pw - 86.0, py + 3.0, 22.0, 22.0))
        nb.button("btn_pr_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(px + pw - 58.0, py + 3.0, 25.0, 22.0))
        nb.button("btn_pr_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(px + pw - 30.0, py + 3.0, 25.0, 22.0))

        # Grid geometry (adaptive steps/bar from Phrase `time_sig` — `WRK-027`)
        ts = self._phrase_time_sig(phrase)
        bpb = beats_per_bar(ts)
        n_steps = steps_per_bar(ts)
        sub_steps = max(1, int(round(beat_subdivision(ts) / 0.25)))
        rail_w = 118.0
        col_hdr_h = 20.0
        footer_h = 20.0
        gx = px + rail_w
        gy = py + PR_HEADER_H + col_hdr_h
        gw = max(160.0, pw - rail_w - 8.0)
        gh = max(140.0, ph - PR_HEADER_H - col_hdr_h - footer_h - 4.0)
        n_rows = max(1, len(lanes))
        col_w = gw / float(n_steps)
        row_h = gh / n_rows
        self._step_grid_rect = (gx, gy, gw, gh)
        self._step_col_w = col_w
        self._step_row_h = row_h

        # Index active notes in the current bar by `(pitch, step_idx)` -> velocity
        bar_start = self.step_bar_idx * bpb
        active_cells: dict[tuple[int, int], int] = {}
        for nt in notes:
            st = float(nt.get("start_beat", 0.0))
            if bar_start - 0.04 <= st < bar_start + bpb - 0.04:
                s_idx = int(round((st - bar_start) / 0.25))
                if 0 <= s_idx < n_steps:
                    p_int = int(nt.get("pitch", 60))
                    v_int = int(nt.get("velocity", 104))
                    active_cells[(p_int, s_idx)] = max(active_cells.get((p_int, s_idx), 0), v_int)

        # Column header numbers (`1 · · · 2 · · · ...`)
        sc.rounded_rect(px + 1, py + PR_HEADER_H, pw - 2, col_hdr_h, fill=C.from_hex(0x0D1526))
        sc.text(px + 10, py + PR_HEADER_H + 4, "KIT PIECE" if eff_mode == "kit" else f"SCALE ({self._get_key()})", font_size=9.5, mono=True, color=C.from_hex(0x64748B))
        for s_i in range(n_steps):
            cx_s = gx + s_i * col_w
            is_beat = (s_i % sub_steps == 0)
            lbl_s = str(s_i // sub_steps + 1) if is_beat else "·"
            sc.text(
                cx_s + col_w * 0.34, py + PR_HEADER_H + 4,
                lbl_s, font_size=10.0, mono=True, bold=is_beat,
                color=C.from_hex(0xE2E8F0 if is_beat else 0x475569),
            )

        # Rows & adaptive Step Pads
        for r_idx, (pitch, label, accent_hex) in enumerate(lanes):
            ry = gy + r_idx * row_h
            sc.rounded_rect(
                px + 4.0, ry + 2.0, rail_w - 8.0, max(12.0, row_h - 4.0), corner_radius=4.0,
                fill=C.from_hex(0x111B2E), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            sc.rounded_rect(px + 6.0, ry + 5.0, 4.0, max(6.0, row_h - 10.0), corner_radius=2.0, fill=C.from_hex(accent_hex))
            sc.text(
                px + 14.0, ry + max(4.0, (row_h - 12.0) * 0.5),
                self._trunc(label, rail_w - 40.0, 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xE2E8F0),
            )
            sc.hit_region(f"step_row:{r_idx}", px + 4.0, ry + 2.0, rail_w - 28.0, max(12.0, row_h - 4.0), cursor="pointer")
            clr_x = px + rail_w - 22.0
            sc.text(clr_x + 4.0, ry + max(4.0, (row_h - 12.0) * 0.5), "×", font_size=10.5, mono=True, color=C.from_hex(0x64748B))
            sc.hit_region(f"step_clear:{r_idx}", clr_x, ry + 2.0, 18.0, max(12.0, row_h - 4.0), cursor="pointer")

            for s_i in range(n_steps):
                sx = gx + s_i * col_w
                grp_alt = ((s_i // sub_steps) % 2 == 0)
                pad_x = sx + 2.0
                pad_y = ry + 3.0
                pad_w = max(8.0, col_w - 4.0)
                pad_h = max(10.0, row_h - 6.0)
                vel = active_cells.get((pitch, s_i), 0)
                if vel > 0:
                    if vel > 115:
                        sc.rounded_rect(
                            pad_x, pad_y, pad_w, pad_h, corner_radius=4.0,
                            fill=C.from_hex(accent_hex), border_width=1.6, border_color=C.from_hex(0xF8FAFC),
                        )
                        sc.text(pad_x + pad_w * 0.34, pad_y + max(2.0, pad_h * 0.22), "▲", font_size=9.0, color=C.from_hex(0x0B1220))
                    elif vel >= 80:
                        sc.rounded_rect(
                            pad_x, pad_y, pad_w, pad_h, corner_radius=4.0,
                            fill=C.from_hex(accent_hex), border_width=1.0, border_color=C.from_hex(0x0F172A),
                        )
                    else:
                        sc.rounded_rect(
                            pad_x, pad_y, pad_w, pad_h, corner_radius=4.0,
                            fill=C.from_hex(0x162238 if grp_alt else 0x0F172A),
                            border_width=1.0, border_color=C.from_hex(accent_hex),
                        )
                        gh_fill = max(4.0, pad_h * 0.45)
                        sc.rounded_rect(
                            pad_x + 2.0, pad_y + pad_h - gh_fill - 1.0, max(4.0, pad_w - 4.0), gh_fill, corner_radius=2.5,
                            fill=C.from_hex(accent_hex),
                        )
                else:
                    sc.rounded_rect(
                        pad_x, pad_y, pad_w, pad_h, corner_radius=4.0,
                        fill=C.from_hex(0x131E33 if grp_alt else 0x0E1627),
                        border_width=1.0, border_color=C.from_hex(0x1E293B),
                    )

        sc.hit_region("step_grid", gx, gy, gw, gh, capture_drag=False, capture_wheel=True, cursor="pointer")

        fy = gy + gh + 3.0
        sc.text(
            px + 10.0, fy,
            "Click: Normal -> Accent ▲ -> Ghost -> Off  ·  Right-click: Erase  ·  Row: Audition  ·  Canonical Phrase notes",
            font_size=9.5, mono=True, color=C.from_hex(0x64748B),
        )

    def _render_piano_roll_grid(
        self,
        ctx: Any,
        px: float,
        py: float,
        pw: float,
        ph: float,
        phrase: Node | None,
        notes: list[dict[str, Any]],
        report: Any,
    ) -> None:
        sc = ctx.screen
        C = self.gesso.Color
        total_beats = self._pr_total_beats()
        self._set_pr_left_beat(self.pr_left_beat)
        grid_y0 = py + PR_HEADER_H + PR_RULER_H
        grid_h = self._pr_grid_h()
        row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
        in_scale = parse_scale_pcs(self._get_key())
        mask_node = self._active_mask_phrase(phrase)
        drum_map = self._active_drum_map()
        cur_vid = self.selected_voice_id
        if drum_map:
            if cur_vid != self._last_drum_framed_voice_id:
                self._auto_frame_drum_map()
                self._last_drum_framed_voice_id = cur_vid
        else:
            self._last_drum_framed_voice_id = None
        rg_raw = phrase.metadata.get("rhythm_grid") if phrase is not None else None
        rg = normalize_rhythm_grid(rg_raw) if isinstance(rg_raw, Mapping) else None
        has_custom_grid = rg is not None and not is_default_grid(rg)
        grid_x = px + KEY_RAIL_W
        grid_w = max(40.0, pw - KEY_RAIL_W)
        ts = self._phrase_time_sig(phrase)
        bpb = beats_per_bar(ts)

        # --- Interactive Moldable Hierarchical Grid Ruler (`PR_RULER_H = 18px`, `SPEC-041`) ---
        ruler_y = py + PR_HEADER_H
        sc.rounded_rect(px + 1, ruler_y, pw - 2, PR_RULER_H, fill=C.from_hex(0x0D1526))
        sc.rounded_rect(px + 1, ruler_y + PR_RULER_H - 1.0, pw - 2, 1.0, fill=C.from_hex(0x1E293B))
        grid_badge_txt = "GRID*" if has_custom_grid else "GRID"
        sc.text(
            px + 6, ruler_y + 4.0,
            grid_badge_txt, font_size=8.8, mono=True, bold=has_custom_grid,
            color=C.from_hex(0xFBBF24 if has_custom_grid else 0x64748B),
        )
        sc.hit_region("pr_grid_badge", px + 1, ruler_y, KEY_RAIL_W - 2, PR_RULER_H, capture_drag=False, cursor="pointer")
        sc.push_clip(grid_x, ruler_y, grid_w - 1, PR_RULER_H)
        # Selected beat/span highlight on ruler
        if self._pr_grid_sel is not None:
            sx0 = max(grid_x, grid_x + (self._pr_grid_sel[0] - self.pr_left_beat) * self.pr_px_per_beat)
            sx1 = min(px + pw, grid_x + (self._pr_grid_sel[1] - self.pr_left_beat) * self.pr_px_per_beat)
            if sx1 > sx0 + 1.0:
                sc.rounded_rect(
                    sx0, ruler_y + 1.0, sx1 - sx0, PR_RULER_H - 3.0, corner_radius=3.0,
                    fill=C(56, 189, 248, 70), border_width=1.0, border_color=C.from_hex(0x38BDF8),
                )
        # Bar numbers & beat ticks on ruler
        bar_idx = max(0, int(math.floor(self.pr_left_beat / max(0.25, bpb))))
        while True:
            b_start = bar_idx * bpb
            if b_start > total_beats + 0.01:
                break
            bx_bar = grid_x + (b_start - self.pr_left_beat) * self.pr_px_per_beat
            if bx_bar > px + pw:
                break
            if bx_bar >= grid_x - 2.0:
                sc.rounded_rect(bx_bar, ruler_y, 1.5, PR_RULER_H, fill=C.from_hex(0x475569))
                b_lbl = f"B1 {ts}" if bar_idx == 0 else f"B{bar_idx + 1}"
                sc.text(bx_bar + 3.0, ruler_y + 4.0, b_lbl, font_size=8.5, mono=True, color=C.from_hex(0x94A3B8))
            b_i = 1.0
            while b_i < bpb - 1e-4:
                bx_b = grid_x + (b_start + b_i - self.pr_left_beat) * self.pr_px_per_beat
                if grid_x <= bx_b <= px + pw:
                    sc.rounded_rect(bx_b, ruler_y + PR_RULER_H - 6.0, 1.0, 5.0, fill=C.from_hex(0x334155))
                b_i += 1.0
            bar_idx += 1

        # Custom span pills (`÷3`, `÷5`, `3:2`, `Sw66`, `3+3+2`) + draggable swing divider handle on ruler
        if rg is not None:
            for sp_b in list_ruler_badges(rg, total_beats):
                rx0 = grid_x + (sp_b.start - self.pr_left_beat) * self.pr_px_per_beat
                rx1 = grid_x + (sp_b.end - self.pr_left_beat) * self.pr_px_per_beat
                if rx1 < grid_x or rx0 > px + pw:
                    continue
                cx0 = max(grid_x, rx0)
                cx1 = min(px + pw, rx1)
                if cx1 - cx0 >= 12.0:
                    sc.rounded_rect(
                        cx0 + 1.0, ruler_y + 2.0, cx1 - cx0 - 2.0, PR_RULER_H - 4.0, corner_radius=3.0,
                        fill=C(245, 158, 11, 75), border_width=1.0, border_color=C.from_hex(0xF59E0B),
                    )
                    lbl_s = f"÷{sp_b.label}" if sp_b.label.isdigit() else sp_b.label
                    sc.text(
                        cx0 + 4.0, ruler_y + 3.5,
                        self._trunc(lbl_s, max(10.0, cx1 - cx0 - 8.0), 8.5, mono=True),
                        font_size=8.5, mono=True, bold=True, color=C.from_hex(0xFEF3C7),
                    )
                    if sp_b.div == 2 and sp_b.ratios and len(sp_b.ratios) == 2:
                        r0, r1 = sp_b.ratios
                        sb_div = sp_b.start + (sp_b.end - sp_b.start) * (r0 / max(1e-6, r0 + r1))
                        dx = grid_x + (sb_div - self.pr_left_beat) * self.pr_px_per_beat
                        if grid_x <= dx <= px + pw:
                            sc.rounded_rect(dx - 2.0, ruler_y + 2.0, 4.0, PR_RULER_H - 4.0, corner_radius=1.5, fill=C.from_hex(0xFBBF24))
        sc.pop_clip()
        sc.hit_region("pr_grid_ruler", grid_x, ruler_y, grid_w, PR_RULER_H, capture_drag=True, cursor="ew-resize")

        sc.push_clip(px + 1, grid_y0, pw - 2, grid_h)
        for r in range(VISIBLE_PITCH_ROWS):
            pitch = self.pr_top_pitch - r
            ry = grid_y0 + r * row_h
            pc = pitch % 12
            is_black = pc in BLACK_PCS
            in_key = pc in in_scale
            drum_lbl = drum_map.get(pitch)
            sc.rounded_rect(
                px + 1, ry, KEY_RAIL_W - 2, row_h - 1,
                fill=C.from_hex(0x2D1F4B if drum_lbl else (0x1E293B if is_black else 0x334155)),
            )
            if drum_lbl:
                sc.text(
                    px + 4, ry + max(1.0, (row_h - 10.0) * 0.4),
                    self._trunc(drum_lbl, KEY_RAIL_W - 8.0, 9.0, mono=True),
                    font_size=9.0, mono=True, bold=True, color=C.from_hex(0xFDE047),
                )
            elif pc == 0 or r % 3 == 0:
                sc.text(
                    px + 6, ry + max(1.0, (row_h - 10.0) * 0.4),
                    midi_name(pitch), font_size=10.0, mono=True,
                    color=C.from_hex(0x38BDF8 if pc == 0 else 0xCBD5E1),
                )
            if mask_node is not None:
                row_col = C.from_hex(0x060A14 if is_black else 0x080D1A)
            elif drum_lbl:
                row_col = C.from_hex(0x18132B)
            else:
                row_col = (
                    C.from_hex(0x132036)
                    if in_key and not is_black
                    else (C.from_hex(0x0E1728) if in_key else C.from_hex(0x090F1C))
                )
            sc.rounded_rect(grid_x, ry, grid_w, row_h - 1, fill=row_col)

        sc.push_clip(grid_x, grid_y0, grid_w - 1, grid_h)
        # Subtle warm amber highlight over custom tuplet / weighted rhythm cells (`SPEC-041`)
        if has_custom_grid and rg is not None:
            for gc in resolve_grid_cells(rg, total_beats, beats_per_bar=bpb):
                if not (gc.is_tuplet or gc.is_weighted or gc.depth > 0):
                    continue
                cx0 = max(grid_x, grid_x + (gc.start - self.pr_left_beat) * self.pr_px_per_beat)
                cx1 = min(px + pw, grid_x + (gc.end - self.pr_left_beat) * self.pr_px_per_beat)
                if cx1 > cx0 + 1.0:
                    sc.rounded_rect(
                        cx0, grid_y0, cx1 - cx0, grid_h,
                        fill=C(245, 158, 11, 22 if gc.depth > 0 else 14),
                    )
        if mask_node is not None:
            m_spans, m_total = compute_phrase_mask_spans(mask_node.payload)
            if m_spans and m_total > 0.0:
                vis_start_b = max(0.0, self.pr_left_beat)
                vis_end_b = min(total_beats, self.pr_left_beat + grid_w / max(10.0, self.pr_px_per_beat) + 1.0)
                k_start = max(0, int(math.floor(vis_start_b / m_total)))
                k_end = int(math.ceil(vis_end_b / m_total))
                oct_fill = C(16, 185, 129, 54)
                exact_fill = C(52, 211, 153, 96)
                exact_bdr = C(110, 231, 183, 130)
                for k_rep in range(k_start, k_end + 1):
                    off_b = k_rep * m_total
                    if off_b >= total_beats - 1e-4:
                        break
                    for sp in m_spans:
                        s_b = off_b + float(sp["start_beat"])
                        e_b = min(total_beats, off_b + float(sp["end_beat"]))
                        if e_b <= vis_start_b or s_b >= vis_end_b:
                            continue
                        mx0 = max(grid_x, grid_x + (s_b - self.pr_left_beat) * self.pr_px_per_beat)
                        mx1 = min(px + pw, grid_x + (e_b - self.pr_left_beat) * self.pr_px_per_beat)
                        mw_s = mx1 - mx0
                        if mw_s <= 1.0:
                            continue
                        pcs_s = sp["pcs"]
                        exact_ps = sp["pitches"]
                        for r in range(VISIBLE_PITCH_ROWS):
                            pitch = self.pr_top_pitch - r
                            if (pitch % 12) not in pcs_s:
                                continue
                            ry = grid_y0 + r * row_h
                            is_exact = pitch in exact_ps
                            sc.rounded_rect(
                                mx0 + 0.5, ry + 0.5, max(2.0, mw_s - 1.0), max(2.0, row_h - 2.0),
                                corner_radius=2.0,
                                fill=exact_fill if is_exact else oct_fill,
                                border_width=0.8 if is_exact else 0.0,
                                border_color=exact_bdr if is_exact else C(0, 0, 0, 0),
                            )
        # Hierarchical vertical grid lines from `core/rhythm_grid.py` (`SPEC-041`)
        if has_custom_grid and rg is not None:
            for gl in resolve_grid_lines(rg, total_beats, beats_per_bar=bpb):
                bx = grid_x + (gl.beat - self.pr_left_beat) * self.pr_px_per_beat
                if bx < grid_x - 2.0 or bx > px + pw + 1.0:
                    continue
                if gl.level == "bar":
                    sc.rounded_rect(bx, grid_y0, 1.5, grid_h, fill=C.from_hex(0x334155))
                elif gl.level == "beat":
                    sc.rounded_rect(bx, grid_y0, 1.0, grid_h, fill=C.from_hex(0x253248))
                elif gl.level == "primary":
                    sc.rounded_rect(
                        bx, grid_y0, 1.0, grid_h,
                        fill=C(245, 158, 11, 88) if gl.is_custom else C.from_hex(0x162033),
                    )
                else:
                    sc.rounded_rect(bx, grid_y0, 0.8, grid_h, fill=C(56, 189, 248, 80))
        else:
            b_step = beat_subdivision(ts)
            bar_idx = max(0, int(math.floor(self.pr_left_beat / max(0.25, bpb))))
            while True:
                b_start = bar_idx * bpb
                if b_start > total_beats + 0.01:
                    break
                bx_bar = grid_x + (b_start - self.pr_left_beat) * self.pr_px_per_beat
                if bx_bar > px + pw:
                    break
                if bx_bar >= grid_x - 2.0:
                    sc.rounded_rect(bx_bar, grid_y0, 1.5, grid_h, fill=C.from_hex(0x334155))
                sub = b_step
                while sub < bpb - 1e-4:
                    bx_s = grid_x + (b_start + sub - self.pr_left_beat) * self.pr_px_per_beat
                    if grid_x <= bx_s <= px + pw:
                        sc.rounded_rect(bx_s, grid_y0, 1.0, grid_h, fill=C.from_hex(0x1E293B))
                    sub += b_step
                bar_idx += 1

        sorted_note_order = sorted(
            range(len(notes)),
            key=lambda i: (float(notes[i].get("start_beat", 0.0)), int(notes[i].get("pitch", 60))),
        )
        syl_by_note_idx: dict[int, tuple[str, bool]] = {}
        for rank, orig_idx in enumerate(sorted_note_order):
            if rank < len(report.pairs):
                pr = report.pairs[rank]
                syl_by_note_idx[orig_idx] = (pr.syllable, pr.is_melisma_extension)
            else:
                explicit_syl = str(notes[orig_idx].get("syllable", "")).strip()
                if explicit_syl:
                    syl_by_note_idx[orig_idx] = (explicit_syl, False)

        for idx, nt in enumerate(notes):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            nx = grid_x + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx + nw < grid_x or nx > px + pw:
                continue
            ny = grid_y0 + row * row_h + 1.0
            nh = max(6.0, row_h - 3.0)
            is_sel = idx in self.selected_note_indices
            shells = list(nt.get("shells") or [])
            badges = note_shell_badges(shells)
            is_outside_mask = (
                mask_node is not None
                and not phrase_mask_is_allowed(mask_node.payload, float(nt.get("start_beat", 0.0)), pitch)
            )
            if phrase is not None and phrase.is_derived:
                base_col = 0xD97706
                bdr_default = 0xFCD34D
            elif is_outside_mask:
                # Non-chord passing/tension tone: distinct warm violet (musical color, not an error!)
                base_col = 0xA855F7 if is_sel else 0x9333EA
                bdr_default = 0xE9D5FF
            else:
                base_col = 0x0EA5E9 if is_sel else 0x0284C7
                bdr_default = 0x7DD3FC
            sc.rounded_rect(
                nx, ny, nw, nh, corner_radius=4.0,
                fill=C.from_hex(base_col),
                border_width=1.8 if (is_sel or shells) else 1.0,
                border_color=C.from_hex(0xF8FAFC if is_sel else (0xFDE047 if shells else bdr_default)),
            )
            syl_info = syl_by_note_idx.get(idx)
            badge_prefix = f"{badges} " if badges else ""
            note_lbl_base = drum_map.get(pitch) or midi_name(pitch)
            if syl_info is not None and nw >= 20.0:
                syl_raw, is_mel = syl_info
                syl_txt = f"~{syl_raw}" if is_mel else syl_raw
                full_lbl = f"{badge_prefix}{syl_txt} · {note_lbl_base}" if nw >= 68.0 else f"{badge_prefix}{syl_txt}"
                max_ch = max(2, int((nw - 6.0) // 6.2))
                shown_lbl = full_lbl if len(full_lbl) <= max_ch else full_lbl[: max(1, max_ch - 1)] + "…"
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 10.0) * 0.35),
                    shown_lbl, font_size=10.0, mono=True, bold=True,
                    color=C.from_hex(0xE2E8F0 if is_mel else 0xFEF08A),
                )
            elif nw >= 20.0:
                lbl_txt = f"{badge_prefix}{note_lbl_base}" if nw >= 38.0 else (badges or note_lbl_base)
                max_ch = max(2, int((nw - 6.0) // 6.0))
                shown_lbl = lbl_txt if len(lbl_txt) <= max_ch else lbl_txt[: max(1, max_ch - 1)] + "…"
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 10.0) * 0.35),
                    shown_lbl, font_size=10.0, mono=True, bold=True,
                    color=C.from_hex(0xFDE047 if (pitch in drum_map) else (0xFEF08A if badges else 0xF8FAFC)),
                )

            # Zero-collision Slide Curves & Draggable Diamond Handles — rendered ONLY for notes wearing `slide` shell!
            sl_sh = find_note_shell(shells, "slide")
            if sl_sh is not None:
                coords = self._slide_handle_coords(nt, row_h, grid_h)
                if coords is not None:
                    (hin_x, hin_y), (hout_x, hout_y), kin_x, kout_x, mid_y = coords
                    gx0 = px
                    gy0 = grid_y0
                    dur_b = _note_dur(nt)
                    in_st = float(sl_sh.get("in_st", 0.0))
                    out_st = float(sl_sh.get("out_st", 0.0))
                    # Lead-in smooth glide curve (cyan)
                    if abs(in_st) > 0.01 and kin_x > hin_x + 1.0:
                        in_pts: list[tuple[float, float]] = []
                        in_b = max(0.01, float(sl_sh.get("in_beats", 0.25)))
                        for si in range(8):
                            u = si / 7.0
                            off_st = slide_pitch_offset_st(
                                {"in_st": in_st, "in_beats": in_b, "out_st": 0.0, "out_beats": 0.0, "curve": sl_sh.get("curve", "smooth")},
                                u * in_b, max(dur_b, in_b), sec_per_beat=1.0,
                            )
                            px_s = gx0 + hin_x + u * (kin_x - hin_x)
                            py_s = gy0 + max(5.0, min(grid_h - 5.0, mid_y - off_st * row_h))
                            in_pts.append((px_s, py_s))
                        sc.polyline(in_pts, stroke_width=2.4, color=C.from_hex(0x38BDF8))
                    # Tail-out smooth glide curve (amber/coral)
                    if abs(out_st) > 0.01 and hout_x > kout_x + 1.0:
                        out_pts: list[tuple[float, float]] = []
                        out_b = max(0.01, float(sl_sh.get("out_beats", 0.25)))
                        for si in range(8):
                            u = si / 7.0
                            off_st = slide_pitch_offset_st(
                                {"in_st": 0.0, "in_beats": 0.0, "out_st": out_st, "out_beats": out_b, "curve": sl_sh.get("curve", "smooth")},
                                max(dur_b, out_b) - (1.0 - u) * out_b, max(dur_b, out_b), sec_per_beat=1.0,
                            )
                            px_s = gx0 + kout_x + u * (hout_x - kout_x)
                            py_s = gy0 + max(5.0, min(grid_h - 5.0, mid_y - off_st * row_h))
                            out_pts.append((px_s, py_s))
                        sc.polyline(out_pts, stroke_width=2.4, color=C.from_hex(0xFB923C))
                    # Draggable diamond handles at start (cyan) and end (amber)
                    r_h = 5.5 if is_sel else 4.5
                    for hx, hy, hcol in ((gx0 + hin_x, gy0 + hin_y, 0x38BDF8), (gx0 + hout_x, gy0 + hout_y, 0xFB923C)):
                        sc.polygon(
                            [(hx, hy - r_h), (hx + r_h, hy), (hx, hy + r_h), (hx - r_h, hy)],
                            fill=C.from_hex(hcol),
                            stroke_width=1.4,
                            stroke_color=C.from_hex(0xF8FAFC),
                        )
        if self._pr_marquee is not None:
            mx0 = px + min(self._pr_marquee["x0"], self._pr_marquee["x1"])
            my0 = grid_y0 + min(self._pr_marquee["y0"], self._pr_marquee["y1"])
            mw0 = abs(self._pr_marquee["x1"] - self._pr_marquee["x0"])
            mh0 = abs(self._pr_marquee["y1"] - self._pr_marquee["y0"])
            sc.rounded_rect(
                mx0, my0, max(2.0, mw0), max(2.0, mh0), corner_radius=3.0,
                fill=C(56, 189, 248, 48), border_width=1.2, border_color=C.from_hex(0x38BDF8),
            )
        sc.pop_clip()
        sc.pop_clip()

        hs_y = grid_y0 + grid_h
        sc.rounded_rect(px + 1, hs_y, pw - 2, PR_HSCROLL_H, fill=C.from_hex(0x0A101E))
        sc.text(
            px + 6, hs_y + 1,
            f"b{self.pr_left_beat:.1f}", font_size=8.5, mono=True, color=C.from_hex(0x64748B),
        )
        vis_beats = self._pr_visible_beats()
        max_left = max(0.0, total_beats - vis_beats)
        frac_w = min(1.0, vis_beats / max(0.01, total_beats))
        thumb_w = max(28.0, (grid_w - 4.0) * frac_w)
        max_travel = max(0.0, (grid_w - 4.0) - thumb_w)
        thumb_x = grid_x + 2.0 + (0.0 if max_left <= 1e-6 else (self.pr_left_beat / max_left) * max_travel)
        thumb_col = 0x38BDF8 if (self._pr_hscroll_drag or max_left > 1e-6) else 0x1E293B
        sc.rounded_rect(
            thumb_x, hs_y + 2.0, thumb_w, PR_HSCROLL_H - 4.0, corner_radius=3.0,
            fill=C.from_hex(thumb_col),
        )

        sc.hit_region(
            "piano_roll", px, grid_y0, pw, grid_h,
            capture_drag=True, capture_wheel=True, cursor="crosshair",
        )
        sc.hit_region(
            "piano_roll_hscroll", grid_x, hs_y, grid_w, PR_HSCROLL_H,
            capture_drag=True, capture_wheel=True, cursor="pointer",
        )

    def _render_phrase_editor(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        phrase = self._active_phrase()
        voice = self._active_voice()

        # Composer Toolbar (adapts cleanly whether Left DAG Outliner Rail is open or collapsed)
        cx, cw = self._content_bounds(vw)
        compact = cw < 1100.0
        sc.rounded_rect(
            cx, 84, cw, 34, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        phrase_opts = [
            (p.id, (_display_name(p)[:14] + "…") if len(_display_name(p)) > 15 else _display_name(p))
            for p in self._phrases()
        ]
        p_w = 144.0 if compact else 190.0
        ren_w = 92.0 if compact else 120.0
        new_w = 54.0 if compact else 72.0
        key_w = 48.0 if compact else 76.0
        gen_w = 62.0 if compact else 74.0
        p_sel_rect = (cx + 6.0, 87.0, p_w, 28.0)
        nb.dropdown("phrase_sel", "Phrase", phrase_opts, value=phrase.id if phrase else "", rect=p_sel_rect)
        if phrase is not None:
            sc.hit_region(f"node:{phrase.id}", *p_sel_rect, capture_drag=False)

        p_ren_rect = (p_sel_rect[0] + p_w + 5.0, 87.0, ren_w, 28.0)
        nb.text_input(
            "phrase_rename", "",
            value=_display_name(phrase) if phrase else "",
            placeholder="Rename...", rect=p_ren_rect,
        )
        new_x = p_ren_rect[0] + ren_w + 5.0
        key_x = new_x + new_w + 5.0
        gen_x = key_x + key_w + 5.0
        for wid, lbl, acc, rect in [
            ("btn_new_phrase", "+ Phrase" if not compact else "+ New", 0x38BDF8, (new_x, 87.0, new_w, 28.0)),
            ("btn_detect_key", "Key→#key" if not compact else "Key", 0x818CF8, (key_x, 87.0, key_w, 28.0)),
            ("btn_open_compose", "ƒ Gen", 0x0284C7 if self.show_compose else 0x0EA5E9, (gen_x, 87.0, gen_w, 28.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        voice_opts = [
            (v.id, (_display_name(v)[:16] + "…") if len(_display_name(v)) > 17 else _display_name(v))
            for v in self._voices()
        ]
        v_w = 166.0 if compact else 196.0
        snap_w = 74.0 if compact else 86.0
        v_rect = (vw - 298.0 - snap_w - 6.0 - v_w, 87.0, v_w, 28.0)

        if phrase is not None and not phrase.is_editable:
            thaw_x = gen_x + gen_w + 5.0
            avail_thaw = v_rect[0] - thaw_x - 6.0
            if avail_thaw >= 36.0:
                thaw_w = min(56.0 if compact else 80.0, avail_thaw)
                nb.button(
                    "btn_thaw_phrase",
                    "Thaw" if thaw_w < 70.0 else "Thaw Copy",
                    accent=C.from_hex(0xF59E0B),
                    rect=(thaw_x, 87.0, thaw_w, 28.0),
                )
        nb.dropdown("voice_sel", "Voice", voice_opts, value=voice.id if voice else "", rect=v_rect)
        if voice is not None:
            sc.hit_region(f"node:{voice.id}", *v_rect, capture_drag=False)

        snap_r = (vw - 298.0 - snap_w, 87.0, snap_w, 28.0)
        rg_cur = self._active_rhythm_grid(phrase)
        if rg_cur is not None and rg_cur.get("default_ratios") is not None and rg_cur["default_subdiv"] == 2:
            snap_val = "swing66"
        elif rg_cur is not None and rg_cur["default_subdiv"] == 3:
            snap_val = "1/8T"
        elif rg_cur is not None and rg_cur["default_subdiv"] == 6:
            snap_val = "1/16T"
        else:
            snap_val = f"{self.snap_beats:g}"
            if snap_val not in ("0.25", "0.5", "1", "2"):
                snap_val = "0.5"
            elif snap_val == "1":
                snap_val = "1.0"
            elif snap_val == "2":
                snap_val = "2.0"
        nb.dropdown(
            "snap_sel", "Snap" if not compact else "",
            [
                ("0.25", "1/16"),
                ("0.5", "1/8"),
                ("1/8T", "1/8T"),
                ("1/16T", "1/16T"),
                ("swing66", "Sw66"),
                ("1.0", "1/4"),
                ("2.0", "1/2"),
            ],
            value=snap_val, rect=snap_r,
        )
        seed_node = self._ensure_seed_node()
        seed_derived = seed_node.is_derived
        seed_box = (vw - 292.0, 86.0, 74.0, 30.0)
        sc.rounded_rect(
            *seed_box, corner_radius=5,
            fill=C.from_hex(0x1E1B12 if seed_derived else 0x0F172A),
            border_width=1.0,
            border_color=C.from_hex(0xF59E0B if seed_derived else 0x334155),
        )
        sc.text(
            vw - 288.0, 95.0,
            "ƒ#" if seed_derived else "#",
            font_size=10.0, mono=True, bold=seed_derived,
            color=C.from_hex(0xFBBF24 if seed_derived else 0x94A3B8),
        )
        seed_r = (vw - 268.0, 87.0, 48.0, 28.0)
        nb.text_input("seed_input", "", value=str(self.seed_value), rect=seed_r)
        sc.hit_region(f"node:{seed_node.id}", *seed_box, capture_drag=False, cursor="pointer")
        q_cnt = self.render_queue_count()
        guide_lbl = "⚡ WASM" if self._active_wasm_voice() is not None else "⚡ Guide"
        for wid, lbl, acc, rect in [
            ("btn_roll_seed", "Rnd", 0x64748B, (vw - 212.0, 87.0, 38.0, 28.0)),
            ("btn_preview_guide", guide_lbl, 0x10B981 if guide_lbl == "⚡ WASM" else 0x22C55E, (vw - 168.0, 87.0, 74.0, 28.0)),
            (
                "btn_render_voice",
                f"✦ +Q ({q_cnt})" if q_cnt > 0 else "✦ Render",
                0x7C3AED if q_cnt > 0 else 0xA855F7,
                (vw - 88.0, 87.0, 76.0, 28.0),
            ),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        # --- Piano Roll / Step Sequencer Card ---
        px, py, pw, ph = self._pr_geometry(vw, vh)
        active_mask_pr = self._active_mask_phrase(phrase)
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.4 if active_mask_pr is not None else 1.2,
            border_color=C.from_hex(0x10B981 if active_mask_pr is not None else 0x334155),
        )
        sc.rounded_rect(px, py, pw, PR_HEADER_H, corner_radius=0, fill=C.from_hex(0x111827))
        length_bars = float(phrase.payload.get("length_bars", 4.0)) if phrase else 4.0
        notes = list(phrase.payload.get("notes") or []) if phrase else []
        lyrics_text = self._phrase_lyrics(phrase) if phrase else ""
        report = align_lyrics_to_notes(lyrics_text, notes)
        derived_mark = " · ƒ DERIVED" if (phrase is not None and phrase.is_derived) else ""

        # View Mode Toggle: Piano Roll | Step Sequencer | Sheet Music (`SPEC-022` / `SPEC-032`) + Meter Selector (`WRK-027`)
        nb.segmented_tabs(
            "phrase_view_tabs",
            [("piano", "Piano"), ("steps", "Steps"), ("score", "Score")],
            value=self.phrase_view_mode,
            rect=(px + 6.0, py + 3.0, 156.0, 22.0),
        )
        pr_ts = self._phrase_time_sig(phrase)
        pr_m_opts = [(ts, ts) for ts in TIME_SIG_PRESETS]
        if pr_ts not in TIME_SIG_PRESETS:
            pr_m_opts.insert(0, (pr_ts, pr_ts))
        nb.dropdown("phrase_meter_sel", "", pr_m_opts, value=pr_ts, rect=(px + 166.0, py + 3.0, 56.0, 22.0))

        if self.phrase_view_mode == "steps":
            sc.text(
                px + 228, py + 7,
                self._trunc(f"{len(notes)}n · {length_bars:.0f}b{derived_mark}", max(60.0, pw - 552.0), 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
            )
            self._render_step_sequencer_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars)
        elif self.phrase_view_mode == "score":
            sc.text(
                px + 228, py + 7,
                self._trunc(f"{len(notes)}n · {length_bars:.0f}b{derived_mark}", max(60.0, pw - 578.0), 10.5),
                font_size=10.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
            )
            self._render_phrase_score_body(ctx, px, py, pw, ph, phrase, voice, notes, length_bars, lyrics_text)
        else:
            # Phrase Mask Selector ("Fraasimaski" — `SPEC-037`): chord phrases sorted first!
            mask_cands = [p for p in self._phrases() if phrase is None or p.id != phrase.id]
            mask_cands.sort(key=lambda p: (0 if (p.is_derived and getattr(p.origin, "command", "") == "phrase.chords") else 1, p.id))
            mask_opts: list[tuple[str, str]] = [("off", "Mask: Off")]
            for mp_n in mask_cands:
                is_chd_m = mp_n.is_derived and getattr(mp_n.origin, "command", "") == "phrase.chords"
                mp_lbl = ("♫ " if is_chd_m else "") + _display_name(mp_n)
                mask_opts.append((mp_n.id, self._trunc(mp_lbl, 118.0, 9.5)))
            cur_mask_val = active_mask_pr.id if active_mask_pr is not None else "off"
            mask_enforced = self._active_mask_enforced(phrase)
            mask_w = 96.0 if (self._pr_grid_sel is not None and active_mask_pr is not None) else (108.0 if self._pr_grid_sel is not None else 134.0)
            nb.dropdown("pr_mask_sel", "", mask_opts, value=cur_mask_val, rect=(px + 226.0, py + 3.0, mask_w, 22.0))
            hdr_info_x = px + 230.0 + mask_w
            if active_mask_pr is not None:
                nb.button(
                    "btn_pr_mask_enforce",
                    "Lock" if mask_enforced else "Free",
                    accent=C.from_hex(0x059669 if mask_enforced else 0x7C3AED),
                    rect=(px + 229.0 + mask_w, py + 3.0, 36.0, 22.0),
                )
                hdr_info_x = px + 269.0 + mask_w
            right_ctrl_x = px + pw - (324.0 if self._pr_grid_sel is not None else 234.0)
            rem_hdr_w = right_ctrl_x - hdr_info_x
            if rem_hdr_w >= 48.0:
                if self._pr_grid_sel is not None:
                    g_lbl = f"Grid [{self._pr_grid_sel[0]:g}..{self._pr_grid_sel[1]:g}b]"
                    sc.text(hdr_info_x, py + 7, self._trunc(g_lbl, rem_hdr_w, 10.0), font_size=10.0, bold=True, color=C.from_hex(0x38BDF8))
                else:
                    sc.text(
                        hdr_info_x, py + 7,
                        self._trunc(
                            f"{midi_name(self.pr_top_pitch - VISIBLE_PITCH_ROWS + 1)}..{midi_name(self.pr_top_pitch)} · {len(notes)}n · {length_bars:.0f}b{derived_mark}",
                            rem_hdr_w, 10.0,
                        ),
                        font_size=10.0, bold=True, color=C.from_hex(0x34D399 if (active_mask_pr is not None and mask_enforced) else (0xC084FC if active_mask_pr is not None else (0xFBBF24 if derived_mark else 0xE2E8F0))),
                    )

            # When a beat/span is selected on the Grid Ruler, show inline hierarchical split pills (`SPEC-041`),
            # while ALWAYS keeping `−b` / `+b` and zoom controls accessible!
            if self._pr_grid_sel is not None:
                gx_p = px + pw - 322.0
                for gwid, glbl, gacc, gw_b in [
                    ("btn_grid_div2", "÷2", 0x334155, 22.0),
                    ("btn_grid_div3", "÷3", 0xD97706, 22.0),
                    ("btn_grid_div4", "÷4", 0x334155, 22.0),
                    ("btn_grid_div5", "÷5", 0xB45309, 22.0),
                    ("btn_grid_sw", "Sw", 0x0284C7, 24.0),
                    ("btn_grid_sw_span", "Sw~", 0x0E7490, 30.0),
                    ("btn_grid_clr", "↺", 0x475569, 20.0),
                ]:
                    nb.button(gwid, glbl, accent=C.from_hex(gacc), rect=(gx_p, py + 3.0, gw_b, 22.0))
                    gx_p += gw_b + 1.5
            elif pw >= 580.0:
                for wid, lbl, acc, rect in [
                    ("btn_pr_oct_down", "-8va", 0x475569, (px + pw - 230.0, py + 3.0, 36.0, 22.0)),
                    ("btn_pr_oct_up", "+8va", 0x475569, (px + pw - 190.0, py + 3.0, 36.0, 22.0)),
                ]:
                    nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

            # Always-visible Bar Length (`−b`/`+b`) and Zoom (`−`/`+`)
            nb.button("btn_pr_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(px + pw - 148.0, py + 3.0, 26.0, 22.0))
            nb.button("btn_pr_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(px + pw - 120.0, py + 3.0, 26.0, 22.0))
            sc.text(
                px + pw - 90, py + 8,
                f"{self.pr_px_per_beat:.0f}px",
                font_size=10.0, mono=True, color=C.from_hex(0x94A3B8),
            )
            z_out_r = (px + pw - 56.0, py + 3.0, 24.0, 22.0)
            z_in_r = (px + pw - 30.0, py + 3.0, 24.0, 22.0)
            nb.button("btn_pr_zoom_out", "−", accent=C.from_hex(0x475569), rect=z_out_r)
            nb.button("btn_pr_zoom_in", "+", accent=C.from_hex(0x475569), rect=z_in_r)
            self._render_piano_roll_grid(ctx, px, py, pw, ph, phrase, notes, report)

        # --- Bottom Realization Take Bar (right-clickable!) ---
        bar_y = py + ph + 6.0
        sc.rounded_rect(
            px, bar_y, pw, 32.0, corner_radius=6,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
            rn = self.controller.graph.get(self.selected_realization_id)
            dur_s = float(rn.payload.get("duration_sec", 0.0))
            eng_id = str(rn.payload.get("metrics", {}).get("engine_id") or rn.payload.get("engine_id", "?"))
            q_st = self.render_node_status(rn.id)
            q_pos = self.render_queue_position(rn.id)
            is_pending = bool(rn.payload.get("pending"))
            if q_st == "rendering":
                state_txt, bar_col = " · ◌ RENDERING...", 0xC084FC
            elif q_st == "queued":
                state_txt, bar_col = f" · ↻ QUEUED #{q_pos}", 0x38BDF8
            elif is_pending:
                state_txt, bar_col = " · ○ EMPTY", 0x94A3B8
            elif self.controller.graph.is_stale(rn.id):
                state_txt, bar_col = " · STALE", 0xF59E0B
            else:
                state_txt, bar_col = "", (0x38BDF8 if self._anchor_hit else 0xE2E8F0)
            prefix = "◆ Anchored:" if self._anchor_hit else "Take:"
            take_bar_txt = self._trunc(
                f"{prefix} {_display_name(rn)} ({eng_id}, {dur_s:.1f}s){state_txt} · {self.render_status}",
                max(80.0, pw - 126.0),
                11.0,
                mono=True,
            )
            sc.text(
                px + 12, bar_y + 9,
                take_bar_txt,
                font_size=11.0, mono=True, color=C.from_hex(bar_col),
            )
            pt_r = (px + pw - 106.0, bar_y + 2.0, 96.0, 28.0)
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x38BDF8), rect=pt_r)
            sc.hit_region(f"node:{rn.id}", px, bar_y, pw - 112.0, 32.0, capture_drag=False)
        else:
            sc.text(
                px + 12, bar_y + 9,
                f"No clip for seed={self.seed_value} — click ⚡ Guide or ✦ Render · {self.render_status}",
                font_size=11.0, mono=True, color=C.from_hex(0x94A3B8),
            )

        # --- Right Dock: Finnish Lyrics & Syllable Guard ---
        rx = px + pw + 12.0
        rw = max(280.0, vw - rx - 12.0)
        sc.rounded_rect(
            rx, py, rw, ph + 38.0, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        syls = syllabify_text(lyrics_text)
        ipa = text_to_ipa(lyrics_text)

        sc.text(rx + 12, py + 10, "Finnish Lyrics & Guard", font_size=12.0, bold=True)
        cur_lnid = str(phrase.payload.get("lyrics_node_id") or "").strip() if phrase is not None else ""
        has_linked_lyr = bool(cur_lnid and cur_lnid in self.controller.graph)
        lyr_target_id = cur_lnid if has_linked_lyr else (phrase.id if phrase else "")
        ta_h = max(72.0, min(124.0, ph * 0.23))
        # BUG-022 fix: cover BOTH header AND the full Lyrics TextArea so right-click works anywhere inside the box!
        if lyr_target_id and lyr_target_id in self.controller.graph:
            sc.hit_region(f"node:{lyr_target_id}", rx, py, rw, 60.0 + ta_h, capture_drag=False)

        is_inst_voice = voice is not None and str(voice.payload.get("role", "instrument")) != "vocal"
        is_overflow = "overflow" in report.status.lower()
        if is_inst_voice and not syls:
            badge_col = C.from_hex(0x334155)
            badge_txt = "INSTRUMENT"
        else:
            badge_col = (
                C.from_hex(0x16A34A)
                if report.status == "ok"
                else (C.from_hex(0xDC2626) if is_overflow else C.from_hex(0x475569))
            )
            badge_label = "OVERFLOW" if is_overflow else report.status.upper()
            badge_txt = f"{report.syllable_count}/{report.note_count} {badge_label}"
        sc.rounded_rect(rx + rw - 134, py + 7, 124, 22, corner_radius=5, fill=badge_col)
        sc.text(
            rx + rw - 126, py + 12,
            badge_txt,
            font_size=10.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC),
        )

        # Lyrics Source Strip (`SPEC-039`): attach/share/detach a canonical `text` lyrics node on ANY editable or derived phrase!
        is_derived_phr = phrase is not None and not phrase.is_editable
        default_src_lbl = "ƒ Auto (inherited)" if is_derived_phr else "Inline (phrase)"
        lyr_opts: list[tuple[str, str]] = [("", default_src_lbl)]
        for tn in self.controller.graph.nodes(kind="text"):
            role = str(tn.payload.get("role", "")).lower()
            if role == "lyrics" or tn.id == cur_lnid:
                t_lbl = _display_name(tn)
                if len(t_lbl) > 22:
                    t_lbl = t_lbl[:21] + "…"
                lyr_opts.append((tn.id, f"¶ {t_lbl}"))
        nb.dropdown(
            "lyrics_source_sel",
            "",
            lyr_opts,
            value=cur_lnid if has_linked_lyr else "",
            rect=(rx + 10.0, py + 34.0, rw - 82.0, 22.0),
        )
        act_lbl = ("× Auto" if is_derived_phr else "× Inline") if has_linked_lyr else "+ Text"
        act_acc = 0x475569 if has_linked_lyr else 0x0284C7
        nb.button(
            "btn_lyrics_source_act",
            act_lbl,
            accent=C.from_hex(act_acc),
            rect=(rx + rw - 68.0, py + 34.0, 58.0, 22.0),
        )

        ta_r = (rx + 10.0, py + 60.0, rw - 20.0, ta_h)
        ta_placeholder = (
            "[Chorus]\nType lyrics (auto-links a text node)..."
            if is_derived_phr
            else ("[Chorus]\nKirjoita suomenkieliset lyriikat..." if not is_inst_voice else "Optional lyrics / notes (instrument voice)...")
        )
        nb.text_area(
            "lyrics_area", "",
            value=lyrics_text,
            placeholder=ta_placeholder,
            rect=ta_r,
        )

        info_y = py + 66 + ta_h
        syl_line = f"Syllables ({len(syls)}): {' · '.join(syls[:10])}" if syls else ("Instrument voice (no lyrics needed)" if is_inst_voice else "Syllables: —")
        ipa_line = f"IPA: {ipa}" if ipa else "IPA: —"
        sc.text(
            rx + 12, info_y,
            self._trunc(syl_line, rw - 24.0, 10.5, mono=True),
            font_size=10.5, mono=True, color=C.from_hex(0x38BDF8 if syls else 0x64748B),
        )
        sc.text(
            rx + 12, info_y + 18,
            self._trunc(ipa_line, rw - 24.0, 10.0, mono=True),
            font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1 if ipa else 0x64748B),
        )
        fast_syl_warn = ""
        if not is_inst_voice and syls and notes:
            spb = 60.0 / max(30.0, float(self._get_bpm()))
            min_ms = min(float(_note_dur(nt)) * spb * 1000.0 for nt in notes[: max(1, len(syls))])
            if min_ms < 145.0:
                fast_syl_warn = f"⚠ Fast syllable ({int(round(min_ms))}ms < 145ms) — consonants may blur"
        active_warn = (str(report.warnings[0]) if report.warnings else "") or fast_syl_warn
        if active_warn and (not is_inst_voice or syls):
            is_fast_only = (not report.warnings) and bool(fast_syl_warn)
            sc.rounded_rect(
                rx + 10, info_y + 36, rw - 20, 22, corner_radius=5,
                fill=C(120, 53, 15, 210) if is_fast_only else C(127, 29, 29, 210),
                border_width=1.0,
                border_color=C.from_hex(0xF59E0B if is_fast_only else 0xF87171),
            )
            sc.text(
                rx + 15, info_y + 41,
                self._trunc(active_warn, rw - 30.0, 9.5, mono=True),
                font_size=9.5, mono=True, color=C.from_hex(0xFEF3C7 if is_fast_only else 0xFECACA),
            )

        # --- Composable Note Shells ("Nuottikuoret") Panel (`SPEC-026` + `WRK-047`) ---
        sh_h = 152.0
        sh_y = py + ph - 38.0 - sh_h
        sc.rounded_rect(
            rx + 10, sh_y, rw - 20, sh_h, corner_radius=6,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x334155),
        )
        sel_idxs = sorted(i for i in self.selected_note_indices if 0 <= i < len(notes))
        sel_nt = notes[sel_idxs[0]] if sel_idxs else None
        worn_shells = list(sel_nt.get("shells") or []) if sel_nt is not None else []
        worn_types = {str(s.get("type", "")) for s in worn_shells}
        if sel_nt is not None:
            _sel_p = int(sel_nt.get("pitch", 60))
            _sel_p_lbl = self._active_drum_map().get(_sel_p) or midi_name(_sel_p)
            sel_title = (
                f"Note Shells · #{sel_idxs[0] + 1} ({_sel_p_lbl})"
                if len(sel_idxs) == 1
                else f"Note Shells · {len(sel_idxs)} notes"
            )
        else:
            sel_title = "Note Shells · select a note"
        sc.text(
            rx + 16, sh_y + 5,
            sel_title,
            font_size=10.2, bold=True, color=C.from_hex(0xE2E8F0 if sel_nt is not None else 0x64748B),
        )

        # 3 compact rows of 4 stackable/exclusive shell toggle buttons
        btn_gap = 4.0
        btn_w = (rw - 32.0 - 3.0 * btn_gap) / 4.0
        shell_rows = [
            [("slide", "↗ Slide"), ("vibrato", "∿ Vib"), ("grace", "♩ Grace"), ("fall", "↘ Fall")],
            [("tremolo", "≡ Trem"), ("volume", "♪ Vol"), ("swell", "◊ Swell"), ("accent", "> Acc")],
            [("staccato", "· Stac"), ("sustain", "Ped Sust"), ("clear", "× Clear")],
        ]
        for r_i, r_items in enumerate(shell_rows):
            by = sh_y + 22.0 + r_i * 26.0
            for c_i, (st_key, st_lbl) in enumerate(r_items):
                bx = rx + 16.0 + c_i * (btn_w + btn_gap)
                w_this = (btn_w * 2.0 + btn_gap) if (st_key == "clear" and len(r_items) == 3) else btn_w
                if st_key == "clear":
                    acc_hex = 0x475569 if worn_types else 0x1E293B
                    nb.button("btn_shell_clear", st_lbl, accent=C.from_hex(acc_hex), rect=(bx, by, w_this, 22.0))
                else:
                    is_on = st_key in worn_types
                    acc_hex = int(NOTE_SHELL_SPECS[st_key]["color_hex"]) if is_on else 0x1E293B
                    nb.button(f"btn_shell_{st_key}", st_lbl, accent=C.from_hex(acc_hex), rect=(bx, by, w_this, 22.0))

        # Active shell parameter quick steppers (row 4 inside Note Shells card)
        py_row = sh_y + 104.0
        active_sh = find_note_shell(worn_shells, self._active_shell_type) or (worn_shells[0] if worn_shells else None)
        if active_sh is not None:
            ast = str(active_sh["type"])
            p_labels: list[str] = []
            if ast == "slide":
                p_labels = [
                    f"In {float(active_sh.get('in_st', 0)):+.1f}st",
                    f"Out {float(active_sh.get('out_st', 0)):+.1f}st",
                ]
            elif ast == "vibrato":
                p_labels = [f"Vib {float(active_sh.get('depth_cents', 38)):.0f}c", f"{float(active_sh.get('rate_hz', 5.8)):.1f}Hz"]
            elif ast == "grace":
                p_labels = [f"Gr {float(active_sh.get('in_st', -1.0)):+.0f}st", f"{float(active_sh.get('in_beats', 0.08)):.2f}b"]
            elif ast == "fall":
                p_labels = [f"Fl {float(active_sh.get('out_st', -4.0)):+.0f}st", f"{float(active_sh.get('out_beats', 0.35)):.2f}b"]
            elif ast == "tremolo":
                p_labels = [f"Tr {int(round(float(active_sh.get('depth', 0.55)) * 100))}%", f"{float(active_sh.get('rate_hz', 10)):.0f}Hz"]
            elif ast == "volume":
                p_labels = [f"Vol {float(active_sh.get('gain_db', 0)):+.1f}dB"]
            elif ast == "swell":
                p_labels = [f"Pk {int(round(float(active_sh.get('peak_pos', 0.65)) * 100))}%", f"Min {int(round(float(active_sh.get('min_gain', 0.25)) * 100))}%"]
            elif ast == "accent":
                p_labels = [f"Acc ×{float(active_sh.get('boost', 1.35)):.2f}", f"Dec {int(round(float(active_sh.get('decay_frac', 0.35)) * 100))}%"]
            elif ast == "staccato":
                p_labels = [f"Gate {int(round(float(active_sh.get('gate', 0.45)) * 100))}%"]
            elif ast == "sustain":
                p_labels = [f"Ped +{float(active_sh.get('extra_beats', 1.5)):.2f}b"]

            col_w = (rw - 32.0 - 4.0) / max(1, len(p_labels))
            for pi, plbl in enumerate(p_labels):
                px0 = rx + 16.0 + pi * (col_w + 4.0)
                sc.text(px0 + 2.0, py_row + 1.0, plbl, font_size=9.5, mono=True, color=C.from_hex(0x38BDF8))
                nb.button(f"btn_sh_p{pi}_dec", "−", accent=C.from_hex(0x334155), rect=(px0, py_row + 16.0, 26.0, 20.0))
                nb.button(f"btn_sh_p{pi}_inc", "+", accent=C.from_hex(0x334155), rect=(px0 + 30.0, py_row + 16.0, 26.0, 20.0))
        else:
            sc.text(
                rx + 16, py_row + 10,
                "Stackable: Slide/Grace/Fall + Vib + Trem + Vol + Sust",
                font_size=9.2, mono=True, color=C.from_hex(0x64748B), max_width=rw - 32,
            )

        if voice is not None:
            vy = py + ph - 32.0
            sc.rounded_rect(
                rx + 10, vy, rw - 20, 62.0, corner_radius=6,
                fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
            )
            sc.text(
                rx + 18, vy + 8,
                f"Voice: {_display_name(voice)} ({voice.payload.get('role', '')})",
                font_size=11.5, bold=True, color=C.from_hex(0xF8FAFC),
            )
            sc.text(
                rx + 18, vy + 28,
                f"Engine: {voice.payload.get('engine_id', '?')} · {voice.payload.get('model_ref', '')}",
                font_size=10.5, mono=True, color=C.from_hex(0x94A3B8), max_width=rw - 36,
            )
            sc.hit_region(f"node:{voice.id}", rx + 10, vy, rw - 20, 62.0, capture_drag=False)

    # --- `ƒ Lab` Focused Piano-Roll Motif Board (`SPEC-035` / `WRK-040`) ---

    def _lab_boards(self) -> list[Node]:
        return [
            n for n in self.controller.graph.nodes(kind="phrase")
            if n.is_derived and getattr(n.origin, "command", "") == "phrase.arrange"
        ]

    def _active_lab_board(self) -> Node | None:
        g = self.controller.graph
        if self._lab_board_id and self._lab_board_id in g and g.get(self._lab_board_id).kind == "phrase":
            return g.get(self._lab_board_id)
        if self.selected_phrase_id and self.selected_phrase_id in g:
            sn = g.get(self.selected_phrase_id)
            if sn.is_derived and getattr(sn.origin, "command", "") == "phrase.arrange":
                self._lab_board_id = sn.id
                return sn
        boards = self._lab_boards()
        if boards:
            self._lab_board_id = boards[0].id
            return boards[0]
        p = self._active_phrase()
        if p is not None:
            self._lab_board_id = p.id
            return p
        ps = self._phrases()
        if ps:
            self._lab_board_id = ps[0].id
            return ps[0]
        return None

    def _lab_blocks_for_node(self, node: Node | None) -> list[dict[str, Any]]:
        """Return placed Motif Block specs for `node` (native for `phrase.arrange`, preview expansion for `concat`/source)."""
        if node is None:
            return []
        g = self.controller.graph
        orig = node.origin
        if node.is_derived and getattr(orig, "command", "") == "phrase.arrange":
            return [dict(b) for b in (orig.params.get("blocks") or ())]
        if node.is_derived and getattr(orig, "command", "") == "phrase.concat":
            out: list[dict[str, Any]] = []
            cur_b = 0.0

            def _expand_concat(nid: str, depth: int = 0) -> None:
                nonlocal cur_b
                if nid not in g or depth > 6:
                    return
                cn = g.get(nid)
                co = cn.origin
                if cn.is_derived and getattr(co, "command", "") == "phrase.concat":
                    for sub_id in co.inputs.get("phrases", ()):
                        _expand_concat(str(sub_id), depth + 1)
                    return
                if cn.kind == "phrase":
                    out.append({"block_id": f"prev_{len(out) + 1}", "phrase_id": cn.id, "start_beat": round(cur_b, 4)})
                    bpb = beats_per_bar(str(cn.payload.get("time_sig") or "4/4"))
                    cur_b += float(Decimal(str(cn.payload.get("length_bars", 4)))) * bpb

            _expand_concat(node.id)
            return out
        return [{"block_id": "prev_1", "phrase_id": node.id, "start_beat": 0.0}]

    def _ensure_editable_lab_board(self, ctx: Any) -> Node | None:
        """Ensure the active `ƒ Lab` target is a canonical `phrase.arrange` board (auto-promoting preview if needed)."""
        bd = self._active_lab_board()
        if bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange":
            return bd
        seed_id = bd.id if bd is not None else None
        base_name = f"{_display_name(bd)} (Board)" if bd is not None else f"Motif Board {len(self._lab_boards()) + 1}"
        # If previewing a nested concat, expand all leaf blocks into the newly created `phrase.arrange` board
        prev_blocks = self._lab_blocks_for_node(bd)
        if bd is not None and len(prev_blocks) > 1:
            res = self.run_command(format_command("phrase.arrange", name=base_name, bars=8), ctx=ctx, toast=False)
            if not res.ok or not res.data.get("node"):
                return None
            new_id = str(res.data["node"]["id"])
            clean_blks = [
                {"block_id": f"b{i + 1}", "phrase_id": str(b["phrase_id"]), "start_beat": float(b.get("start_beat", 0.0))}
                for i, b in enumerate(prev_blocks)
            ]
            self.controller.command_update_procedural_phrase({"node_id": new_id, "params": {"blocks": clean_blks}})
        else:
            res = self.run_command(
                format_command("phrase.arrange", name=base_name, bars=8, seed_phrase=seed_id),
                ctx=ctx,
                toast=False,
            )
            if not res.ok or not res.data.get("node"):
                return None
            new_id = str(res.data["node"]["id"])
        self._lab_board_id = new_id
        self.selected_phrase_id = new_id
        self.focal_node_id = new_id
        return self.controller.graph.get(new_id)

    def _lab_selected_block(self, board: Node | None) -> dict[str, Any] | None:
        blocks = self._lab_blocks_for_node(board)
        if not blocks:
            return None
        if self._lab_selected_block_id:
            found = next((b for b in blocks if str(b.get("block_id")) == self._lab_selected_block_id), None)
            if found is not None:
                return found
        self._lab_selected_block_id = str(blocks[0].get("block_id"))
        return blocks[0]

    def _sync_lab_editors_from_selected_block(self) -> None:
        """Populate inline Chords / Euclidean editors from the selected block's source phrase when applicable."""
        g = self.controller.graph
        bd = self._active_lab_board()
        blk = self._lab_selected_block(bd)
        if blk is None:
            return
        spid = str(blk.get("phrase_id") or "")
        if not spid or spid not in g:
            return
        src = g.get(spid)
        if not src.is_derived or src.origin is None or not hasattr(src.origin, "command"):
            return
        cmd = str(src.origin.command)
        if cmd == "phrase.chords":
            pid_txt = src.origin.inputs.get("progression", ("",))[0]
            if pid_txt and pid_txt in g:
                self._lab_chd_prog = g.get(pid_txt).as_text()
            raw_b_p = src.origin.params.get("bars", "auto")
            if raw_b_p is None or (isinstance(raw_b_p, str) and raw_b_p.strip().lower() in ("", "auto", "none")):
                self._lab_chd_bars = "auto"
            else:
                self._lab_chd_bars = f"{float(raw_b_p):g}"
            self._lab_chd_oct = str(int(src.origin.params.get("octave", 3)))
            self._lab_chd_voicing = str(src.origin.params.get("voicing", "close"))
            self._lab_chd_gate = f"{float(src.origin.params.get('gate', 0.95)):g}"
        elif cmd == "phrase.euclidean":
            for ek, attr in (("k", "_lab_euc_k"), ("n", "_lab_euc_n"), ("rot", "_lab_euc_rot")):
                nid = src.origin.inputs.get(ek, ("",))[0]
                if nid and nid in g:
                    setattr(self, attr, str(int(g.get(nid).as_decimal())))
            self._lab_euc_step = f"{float(src.origin.params.get('step_beats', 0.5)):g}"
            self._lab_euc_bars = f"{float(src.origin.params.get('bars', 2)):g}"
            self._lab_euc_pitch = str(int(src.origin.params.get("pitch", 60)))

    def _lab_vscroll_from_local_y(self, ctx: Any, ly: float) -> None:
        bout = self._lab_board_out
        if bout is None or bout.grid_h <= 1.0:
            return
        min_top = LAB_MIN_PITCH + bout.visible_rows - 1
        span = max(1, LAB_MAX_PITCH - min_top)
        full_rows = max(1, LAB_MAX_PITCH - LAB_MIN_PITCH + 1)
        thumb_h = max(24.0, (bout.grid_h - 4.0) * min(1.0, bout.visible_rows / float(full_rows)))
        travel = max(1.0, (bout.grid_h - 4.0) - thumb_h)
        frac = max(0.0, min(1.0, (ly - 2.0 - thumb_h * 0.5) / travel))
        new_top = int(round(LAB_MAX_PITCH - frac * span))
        new_top = max(min_top, min(LAB_MAX_PITCH, new_top))
        if new_top != self._lab_top_pitch:
            self._lab_top_pitch = new_top
            self._render_studio(ctx)

    def _lab_hscroll_from_local_x(self, ctx: Any, lx: float) -> None:
        bout = self._lab_board_out
        if bout is None or bout.grid_w <= 1.0:
            return
        vis_b = bout.grid_w / max(10.0, bout.px_per_beat)
        max_left = max(0.0, bout.total_beats - vis_b)
        if max_left <= 1e-6:
            if self._lab_left_beat != 0.0:
                self._lab_left_beat = 0.0
                self._render_studio(ctx)
            return
        thumb_w = max(28.0, (bout.grid_w - 4.0) * min(1.0, vis_b / max(0.01, bout.total_beats)))
        travel = max(1.0, (bout.grid_w - 4.0) - thumb_w)
        frac = max(0.0, min(1.0, (lx - 2.0 - thumb_w * 0.5) / travel))
        new_left = round(frac * max_left, 2)
        if abs(new_left - self._lab_left_beat) >= 0.01:
            self._lab_left_beat = new_left
            self._render_studio(ctx)

    def _update_lab_cut_hover(self, ctx: Any, ev: dict[str, Any]) -> None:
        """Track snapped cut-line beat & hovered block while the interactive `✂ Cut` tool is active."""
        bout = self._lab_board_out
        if bout is None:
            return
        scr = ev.get("screen") or [0.0, 0.0]
        sx, sy = float(scr[0]), float(scr[1])
        raw_beat = bout.left_beat + (sx - bout.grid_x) / max(10.0, bout.px_per_beat)
        mods = ev.get("modifiers") or {}
        snap = 0.25 if mods.get("alt") else max(0.25, float(self._lab_snap_beats))
        snapped = max(0.0, round(raw_beat / snap) * snap)
        hov_id: str | None = None
        for b in reversed(bout.blocks):
            if b.x <= sx <= b.x + b.w and b.y <= sy <= b.y + b.h:
                hov_id = b.block_id
                break
        if snapped != self._lab_cut_hover_beat or hov_id != self._lab_cut_hover_block_id:
            self._lab_cut_hover_beat = snapped
            self._lab_cut_hover_block_id = hov_id
            self._render_studio(ctx)

    def _handle_lab_board_pointer_down(self, ctx: Any, ev: dict[str, Any], btn: str, sx: float, sy: float) -> None:
        bout = self._lab_board_out
        if bout is None:
            return
        hit: MotifBlockHit | None = None
        for b in reversed(bout.blocks):
            if b.x <= sx <= b.x + b.w and b.y <= sy <= b.y + b.h:
                hit = b
                break
        if hit is None:
            if btn == "left":
                self._lab_selected_block_id = None
                self._render_studio(ctx)
            return

        if btn == "right":
            self._lab_selected_block_id = hit.block_id
            self._sync_lab_editors_from_selected_block()
            if hit.phrase_id in self.controller.graph:
                self.open_context_menu(hit.phrase_id, sx, sy)
            self._render_studio(ctx)
            return

        if btn != "left":
            return

        # Interactive `✂ Cut` tool: click anywhere inside a block to slice it at the exact snapped beat!
        if self._lab_tool == "cut":
            bd = self._active_lab_board()
            is_native = bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange"
            if not is_native:
                bd = self._ensure_editable_lab_board(ctx)
                if bd is None:
                    return
                new_blks = self._lab_blocks_for_node(bd)
                matched = next((b for b in new_blks if str(b.get("phrase_id")) == hit.phrase_id and abs(float(b.get("start_beat", 0.0)) - hit.start_beat) < 0.1), None)
                if matched is None and new_blks:
                    matched = new_blks[0]
                if matched is None:
                    return
                blk_id = str(matched["block_id"])
            else:
                blk_id = hit.block_id
            raw_b = bout.left_beat + (sx - bout.grid_x) / max(10.0, bout.px_per_beat)
            mods = ev.get("modifiers") or {}
            snap = 0.25 if mods.get("alt") else max(0.25, float(self._lab_snap_beats))
            cut_b = max(0.0, round(raw_b / snap) * snap)
            # If snapped beat falls on the edge, fall back to fine 0.25-beat snap inside block
            if not (hit.start_beat + 0.125 < cut_b < hit.start_beat + hit.dur_beats - 0.125):
                cut_b = round(raw_b * 4.0) / 4.0
            if hit.start_beat + 0.125 < cut_b < hit.start_beat + hit.dur_beats - 0.125:
                res = self.run_command(
                    format_command("lab.split_block", bd.id, block_id=blk_id, beat=round(cut_b, 4)),
                    ctx=ctx,
                    toast=True,
                )
                if res.ok and res.data.get("right_block_id"):
                    self._lab_selected_block_id = str(res.data["right_block_id"])
                    self._sync_lab_editors_from_selected_block()
            else:
                self._lab_selected_block_id = blk_id
                self._render_studio(ctx)
            return

        now_ts = time.monotonic()
        is_dbl = (self._lab_last_click_blk == hit.block_id) and ((now_ts - self._lab_last_click_ts) < 0.38)
        self._lab_last_click_blk = hit.block_id
        self._lab_last_click_ts = now_ts
        self._lab_selected_block_id = hit.block_id
        self._lab_fx_scroll = 0
        self._sync_lab_editors_from_selected_block()

        if is_dbl and hit.phrase_id in self.controller.graph:
            self.run_command(format_command("view.focus", hit.phrase_id, open_editor=True), ctx=ctx, toast=False)
            return

        bd = self._active_lab_board()
        is_native = bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange"
        if not is_native:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is None:
                return
            new_blks = self._lab_blocks_for_node(bd)
            matched = next((b for b in new_blks if str(b.get("phrase_id")) == hit.phrase_id and abs(float(b.get("start_beat", 0.0)) - hit.start_beat) < 0.1), None)
            if matched is None and new_blks:
                matched = new_blks[0]
            if matched is None:
                return
            blk_id = str(matched["block_id"])
            self._lab_selected_block_id = blk_id
        else:
            blk_id = hit.block_id

        mods = ev.get("modifiers") or {}
        if mods.get("alt"):
            res = self.run_command(format_command("lab.dup_block", bd.id, block_id=blk_id, beat=hit.start_beat), ctx=ctx, toast=False)
            if res.ok and res.data.get("block_id"):
                blk_id = str(res.data["block_id"])
                self._lab_selected_block_id = blk_id

        if hit.w >= 26.0 and (sx - hit.x) <= LAB_TRIM_EDGE_PX:
            mode = "trim_left"
        elif hit.w >= 26.0 and (hit.x + hit.w - sx) <= LAB_TRIM_EDGE_PX:
            mode = "trim_right"
        else:
            mode = "move"

        loc = ev.get("local") or [sx - bout.grid_x, sy - bout.grid_y]
        lx = float(loc[0]) if isinstance(loc, list) and len(loc) >= 1 else (sx - bout.grid_x)
        ly = float(loc[1]) if isinstance(loc, list) and len(loc) >= 2 else (sy - bout.grid_y)
        self._lab_drag = {
            "board_id": bd.id,
            "block_id": blk_id,
            "mode": mode,
            "start_lx": lx,
            "start_ly": ly,
            "orig_beat": hit.start_beat,
            "orig_tr": hit.transpose,
            "orig_dia": hit.diatonic_shift,
            "orig_ts": hit.trim_start_beats,
            "orig_te": hit.trim_end_beats,
            "src_total": hit.src_total_beats,
            "time_scale": hit.time_scale,
            "last_beat": hit.start_beat,
            "last_tr": hit.transpose,
            "last_dia": hit.diatonic_shift,
            "last_ts": hit.trim_start_beats,
            "last_te": hit.trim_end_beats,
        }
        self._render_studio(ctx)

    def _handle_lab_board_pointer_move(self, ctx: Any, ev: dict[str, Any]) -> None:
        drag = self._lab_drag
        bout = self._lab_board_out
        if drag is None or bout is None:
            return
        loc = ev.get("local")
        if not isinstance(loc, list) or len(loc) < 2:
            return
        lx, ly = float(loc[0]), float(loc[1])
        dx_beats = (lx - float(drag["start_lx"])) / max(10.0, bout.px_per_beat)
        snap = max(0.25, float(self._lab_snap_beats))
        bid = str(drag["board_id"])
        blk_id = str(drag["block_id"])
        mode = str(drag["mode"])

        if mode == "move":
            new_b = max(0.0, round((float(drag["orig_beat"]) + dx_beats) / snap) * snap)
            dy_rows = int(round((float(drag["start_ly"]) - ly) / max(4.0, bout.row_h)))
            mods = ev.get("modifiers") or {}
            use_dia = (self._lab_pitch_mode == "diatonic") ^ bool(mods.get("shift"))
            if use_dia:
                dia_steps = int(round(dy_rows * (7.0 / 12.0)))
                new_tr = int(drag["orig_tr"])
                new_dia = max(-14, min(14, int(drag["orig_dia"]) + dia_steps))
            else:
                new_tr = max(-36, min(36, int(drag["orig_tr"]) + dy_rows))
                new_dia = int(drag["orig_dia"])

            if (
                abs(new_b - float(drag["last_beat"])) > 1e-4
                or new_tr != int(drag["last_tr"])
                or new_dia != int(drag["last_dia"])
            ):
                drag["last_beat"] = new_b
                drag["last_tr"] = new_tr
                drag["last_dia"] = new_dia
                self.run_command(
                    format_command(
                        "lab.update_block",
                        bid,
                        block_id=blk_id,
                        beat=round(new_b, 4),
                        transpose=new_tr,
                        diatonic_shift=new_dia,
                    ),
                    ctx=ctx,
                    toast=False,
                )
        elif mode == "trim_right":
            t_sc = max(0.125, float(drag["time_scale"]))
            orig_dur = max(0.25, (float(drag["orig_te"]) - float(drag["orig_ts"])) * t_sc)
            new_dur = max(snap, round((orig_dur + dx_beats) / snap) * snap)
            new_te = min(float(drag["src_total"]), round(float(drag["orig_ts"]) + new_dur / t_sc, 4))
            if new_te > float(drag["orig_ts"]) + 0.125 and abs(new_te - float(drag["last_te"])) > 1e-4:
                drag["last_te"] = new_te
                self.run_command(
                    format_command("lab.update_block", bid, block_id=blk_id, trim_end=new_te),
                    ctx=ctx,
                    toast=False,
                )
        elif mode == "trim_left":
            t_sc = max(0.125, float(drag["time_scale"]))
            snapped_dx = round(dx_beats / snap) * snap
            new_ts = max(0.0, min(float(drag["orig_te"]) - 0.5 / t_sc, round(float(drag["orig_ts"]) + snapped_dx / t_sc, 4)))
            eff_dx = (new_ts - float(drag["orig_ts"])) * t_sc
            new_b = max(0.0, round(float(drag["orig_beat"]) + eff_dx, 4))
            if abs(new_ts - float(drag["last_ts"])) > 1e-4:
                drag["last_ts"] = new_ts
                drag["last_beat"] = new_b
                self.run_command(
                    format_command("lab.update_block", bid, block_id=blk_id, beat=new_b, trim_start=new_ts),
                    ctx=ctx,
                    toast=False,
                )

    def _lab_rhythm_phrase_candidates(self, board: Node | None) -> list[Node]:
        """Return cycle-safe candidate phrases for `rhythm` FX modules (Euclidean phrases sorted first)."""
        g = self.controller.graph
        disallowed: set[str] = set()
        if board is not None and board.is_derived and getattr(board.origin, "command", "") == "phrase.arrange":
            disallowed = {board.id} | set(g.downstream(board.id, recursive=True))
        cands = [p for p in self._phrases() if p.id not in disallowed]
        cands.sort(key=lambda p: (0 if (p.is_derived and getattr(p.origin, "command", "") == "phrase.euclidean") else 1, p.id))
        return cands

    def _lab_chord_phrase_candidates(self, board: Node | None) -> list[Node]:
        """Return cycle-safe candidate phrases for `follow_chords` FX modules (`phrase.chords` sorted first)."""
        g = self.controller.graph
        disallowed: set[str] = set()
        if board is not None and board.is_derived and getattr(board.origin, "command", "") == "phrase.arrange":
            disallowed = {board.id} | set(g.downstream(board.id, recursive=True))
        cands = [p for p in self._phrases() if p.id not in disallowed]
        cands.sort(key=lambda p: (0 if (p.is_derived and getattr(p.origin, "command", "") == "phrase.chords") else 1, p.id))
        return cands

    def _wire_phrase_lab_handlers(self, nb: Any) -> None:
        """Register CommandBus handlers for the focused `ƒ Lab` Motif Board (`SPEC-035` + `SPEC-036`)."""

        def _update_sel_block(ctx: Any, **kw: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is None:
                return
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            self.run_command(
                format_command("lab.update_block", bd.id, block_id=str(blk["block_id"]), **kw),
                ctx=ctx,
                toast=False,
            )

        def _add_fx_to_sel(ctx: Any, kind: str, **kw: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is None or blk is None:
                ctx.toast("Select a Motif Block first")
                return
            if kind == "rhythm" and not kw.get("phrase_id"):
                cands = self._lab_rhythm_phrase_candidates(bd)
                if cands:
                    kw["phrase_id"] = cands[0].id
            if kind == "follow_chords" and not kw.get("phrase_id"):
                cands = self._lab_chord_phrase_candidates(bd)
                if cands:
                    kw["phrase_id"] = cands[0].id
            res = self.run_command(
                format_command("lab.fx_add", bd.id, block_id=str(blk["block_id"]), kind=kind, **kw),
                ctx=ctx,
                toast=False,
            )
            if res.ok:
                self._lab_right_tab = "fx"
                new_blk = self._lab_selected_block(self._active_lab_board())
                n_fx = len((new_blk or {}).get("fx") or ())
                if n_fx > 4:
                    self._lab_fx_scroll = n_fx - 4
                self._render_studio(ctx)

        def _slot_fx_context(slot_i: int) -> tuple[Node | None, dict[str, Any] | None, dict[str, Any] | None]:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if bd is None or blk is None:
                return None, None, None
            fx_list = list(blk.get("fx") or ())
            idx = self._lab_fx_scroll + slot_i
            if idx < 0 or idx >= len(fx_list):
                return bd, blk, None
            return bd, blk, fx_list[idx]

        @nb.on_change("lab_board_sel")
        def _on_lab_board_sel(ctx: Any) -> None:
            nid = str(ctx.value("lab_board_sel")).strip()
            if nid and nid in self.controller.graph:
                self._lab_board_id = nid
                self.selected_phrase_id = nid
                self.focal_node_id = nid
                self._lab_selected_block_id = None
                self._lab_left_beat = 0.0
                self._lab_fx_scroll = 0
                self._render_studio(ctx)

        @nb.on_change("lab_board_rename")
        def _on_lab_board_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            bd = self._active_lab_board()
            val = str(ev.get("value", "")).strip()
            if bd is not None and val and val != _display_name(bd):
                self.run_command(format_command("node.rename", bd.id, val), ctx=ctx)

        @nb.on_click("btn_lab_new_board")
        def _on_lab_new_board(ctx: Any) -> None:
            res = self.run_command(format_command("phrase.arrange", bars=8), ctx=ctx)
            if res.ok and res.data.get("node"):
                nid = str(res.data["node"]["id"])
                self._lab_board_id = nid
                self.selected_phrase_id = nid
                self.focal_node_id = nid
                self._lab_selected_block_id = None

        @nb.on_click("btn_lab_tool_select")
        def _on_lab_tool_select(ctx: Any) -> None:
            self._lab_tool = "select"
            self._lab_cut_hover_beat = None
            self._lab_cut_hover_block_id = None
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tool_cut")
        def _on_lab_tool_cut(ctx: Any) -> None:
            self._lab_tool = "select" if self._lab_tool == "cut" else "cut"
            self._lab_cut_hover_beat = None
            self._lab_cut_hover_block_id = None
            self._render_studio(ctx)

        @nb.on_click("btn_lab_pitch_mode")
        def _on_lab_pitch_mode(ctx: Any) -> None:
            self._lab_pitch_mode = "diatonic" if self._lab_pitch_mode == "chromatic" else "chromatic"
            self._render_studio(ctx)

        @nb.on_change("lab_snap_sel")
        def _on_lab_snap_sel(ctx: Any) -> None:
            try:
                self._lab_snap_beats = max(0.25, float(ctx.value("lab_snap_sel")))
            except ValueError:
                pass
            self._render_studio(ctx)

        @nb.on_click("btn_lab_bars_dec")
        def _on_lab_bars_dec(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is not None:
                cur = int(round(float(Decimal(str(bd.payload.get("length_bars", 8))))))
                self.run_command(format_command("lab.set_bars", bd.id, bars=max(1, cur - 1)), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_bars_inc")
        def _on_lab_bars_inc(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            if bd is not None:
                cur = int(round(float(Decimal(str(bd.payload.get("length_bars", 8))))))
                self.run_command(format_command("lab.set_bars", bd.id, bars=min(128, cur + 2)), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_zoom_out")
        def _on_lab_zoom_out(ctx: Any) -> None:
            self._lab_px_per_beat = max(14.0, round(self._lab_px_per_beat * 0.82, 1))
            self._render_studio(ctx)

        @nb.on_click("btn_lab_zoom_in")
        def _on_lab_zoom_in(ctx: Any) -> None:
            self._lab_px_per_beat = min(96.0, round(self._lab_px_per_beat * 1.22, 1))
            self._render_studio(ctx)

        @nb.on_click("btn_lab_play_board")
        def _on_lab_play_board(ctx: Any) -> None:
            bd = self._active_lab_board()
            if bd is not None:
                if bd.is_derived and self.controller.graph.is_stale(bd.id) and str(getattr(bd.origin, "command", "")).startswith("phrase."):
                    self.controller.runner.recompute_all_stale(self.controller.graph, target_ids=[bd.id])
                    self.controller._save()
                was_same = self.is_playing and self.play_mode == "melody" and self.selected_phrase_id == bd.id
                self.selected_phrase_id = bd.id
                self.focal_node_id = bd.id
                if was_same:
                    self.stop_playback()
                else:
                    self._start_playback(mode="melody")
                self._render_studio(ctx)

        @nb.on_change("lab_pal_search")
        def _on_lab_pal_search(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_pal_search = str(ev.get("value", ""))
            self._lab_pal_scroll = 0
            self._render_studio(ctx)

        @nb.on_click("btn_lab_new_phrase")
        def _on_lab_new_phrase(ctx: Any) -> None:
            res = self.run_command("phrase.create bars=4", ctx=ctx)
            if res.ok and res.data.get("node"):
                self.run_command(format_command("view.focus", str(res.data["node"]["id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_new_chords")
        def _on_lab_new_chords(ctx: Any) -> None:
            self._lab_right_tab = "chords"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_new_euclid")
        def _on_lab_new_euclid(ctx: Any) -> None:
            self._lab_right_tab = "euclid"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tab_fx")
        def _on_lab_tab_fx(ctx: Any) -> None:
            self._lab_right_tab = "fx"
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tab_chords")
        def _on_lab_tab_chords(ctx: Any) -> None:
            self._lab_right_tab = "chords"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        @nb.on_click("btn_lab_tab_euclid")
        def _on_lab_tab_euclid(ctx: Any) -> None:
            self._lab_right_tab = "euclid"
            self._sync_lab_editors_from_selected_block()
            self._render_studio(ctx)

        # --- Bottom Quick Strip Handlers ---

        @nb.on_click("btn_lab_blk_dup")
        def _on_lab_blk_dup(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is not None and blk is not None:
                res = self.run_command(format_command("lab.dup_block", bd.id, block_id=str(blk["block_id"])), ctx=ctx)
                if res.ok and res.data.get("block_id"):
                    self._lab_selected_block_id = str(res.data["block_id"])

        def _make_blk_pitch(delta_semi: int) -> Any:
            def _h(ctx: Any) -> None:
                bd = self._ensure_editable_lab_board(ctx)
                blk = self._lab_selected_block(bd)
                if bd is None or blk is None:
                    return
                if self._lab_pitch_mode == "diatonic" and abs(delta_semi) == 1:
                    cur = int(blk.get("diatonic_shift", 0) or 0)
                    _update_sel_block(ctx, diatonic_shift=cur + delta_semi)
                else:
                    cur = int(blk.get("transpose", 0) or 0)
                    _update_sel_block(ctx, transpose=cur + delta_semi)
            return _h

        nb.on_click("btn_lab_blk_dn1")(_make_blk_pitch(-1))
        nb.on_click("btn_lab_blk_up1")(_make_blk_pitch(1))
        nb.on_click("btn_lab_blk_dn12")(_make_blk_pitch(-12))
        nb.on_click("btn_lab_blk_up12")(_make_blk_pitch(12))

        @nb.on_click("btn_lab_blk_mute")
        def _on_lab_blk_mute(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if blk is not None:
                _update_sel_block(ctx, mute=not bool(blk.get("mute", False)))

        @nb.on_click("btn_lab_blk_src")
        def _on_lab_blk_src(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is not None and str(blk.get("phrase_id")) in self.controller.graph:
                self.run_command(format_command("view.focus", str(blk["phrase_id"]), open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_lab_blk_del")
        def _on_lab_blk_del(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is not None and blk is not None:
                self.run_command(format_command("lab.delete_block", bd.id, block_id=str(blk["block_id"])), ctx=ctx)
                self._lab_selected_block_id = None

        # --- Stackable Block FX Rack Handlers (`SPEC-036`) ---

        @nb.on_change("lab_fx_add_kind")
        def _on_lab_fx_add_kind(ctx: Any) -> None:
            self._lab_fx_add_kind = str(ctx.value("lab_fx_add_kind")).strip().lower() or "voicing"

        @nb.on_click("btn_lab_fx_add")
        def _on_lab_fx_add(ctx: Any) -> None:
            _add_fx_to_sel(ctx, self._lab_fx_add_kind)

        @nb.on_click("btn_lab_qfx_open")
        def _on_lab_qfx_open(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "voicing", shape="open", octaves="0")

        @nb.on_click("btn_lab_qfx_oct")
        def _on_lab_qfx_oct(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "voicing", shape="keep", octaves="-1,0")

        @nb.on_click("btn_lab_qfx_arp")
        def _on_lab_qfx_arp(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "arp", pattern="up", rate=0.5, octaves=1)

        @nb.on_click("btn_lab_qfx_rhy")
        def _on_lab_qfx_rhy(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "rhythm", mode="chord")

        @nb.on_click("btn_lab_qfx_harm")
        def _on_lab_qfx_harm(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "harmonize", degree=3, include_source=True)

        @nb.on_click("btn_lab_qfx_swg")
        def _on_lab_qfx_swg(ctx: Any) -> None:
            _add_fx_to_sel(ctx, "swing", amount=0.667, grid_beats=0.5)

        @nb.on_click("btn_lab_fx_scroll_up")
        def _on_lab_fx_scroll_up(ctx: Any) -> None:
            self._lab_fx_scroll = max(0, self._lab_fx_scroll - 1)
            self._render_studio(ctx)

        @nb.on_click("btn_lab_fx_scroll_dn")
        def _on_lab_fx_scroll_dn(ctx: Any) -> None:
            self._lab_fx_scroll += 1
            self._render_studio(ctx)

        for _si in range(8):
            def _make_fx_slot_handlers(slot_i: int) -> None:
                @nb.on_click(f"btn_lab_fx_tog_{slot_i}")
                def _on_tog(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_update", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), enabled=not bool(mod.get("enabled", True))),
                            ctx=ctx, toast=False,
                        )

                @nb.on_click(f"btn_lab_fx_up_{slot_i}")
                def _on_up(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_move", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), dir="up"),
                            ctx=ctx, toast=False,
                        )

                @nb.on_click(f"btn_lab_fx_dn_{slot_i}")
                def _on_dn(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_move", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), dir="down"),
                            ctx=ctx, toast=False,
                        )

                @nb.on_click(f"btn_lab_fx_del_{slot_i}")
                def _on_del(ctx: Any) -> None:
                    bd, blk, mod = _slot_fx_context(slot_i)
                    if bd is not None and blk is not None and mod is not None:
                        bd = self._ensure_editable_lab_board(ctx) or bd
                        self.run_command(
                            format_command("lab.fx_delete", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"])),
                            ctx=ctx, toast=False,
                        )

                def _make_sel_handler(p_idx: int) -> Any:
                    wid = f"lab_fx_sel{p_idx}_{slot_i}"

                    def _on_sel(ctx: Any) -> None:
                        bd, blk, mod = _slot_fx_context(slot_i)
                        if bd is None or blk is None or mod is None:
                            return
                        val = str(ctx.value(wid)).strip()
                        mk = str(mod["kind"])
                        kw_u: dict[str, Any] = {}
                        if mk == "voicing":
                            if p_idx == 1:
                                kw_u["shape"] = val
                            elif p_idx == 2:
                                kw_u["octaves"] = val
                            elif p_idx == 3:
                                kw_u["bass_oct"] = int(val)
                            elif p_idx == 4:
                                kw_u["top_oct"] = int(val)
                        elif mk == "arp":
                            if p_idx == 1:
                                kw_u["pattern"] = val
                            elif p_idx == 2:
                                kw_u["rate"] = float(val)
                            elif p_idx == 3:
                                kw_u["octaves"] = int(val)
                            elif p_idx == 4:
                                kw_u["gate"] = float(val)
                        elif mk == "rhythm":
                            if p_idx == 1:
                                kw_u["phrase_id"] = val
                            elif p_idx == 2:
                                kw_u["mode"] = val
                        elif mk == "swing":
                            if p_idx == 1:
                                kw_u["amount"] = float(val)
                            elif p_idx == 2:
                                kw_u["grid_beats"] = float(val)
                        elif mk == "follow_chords":
                            if p_idx == 1:
                                kw_u["phrase_id"] = val
                            elif p_idx == 2:
                                kw_u["mode"] = val
                        elif mk == "harmonize":
                            if p_idx == 1:
                                kw_u["degree"] = int(val)
                            elif p_idx == 2:
                                kw_u["include_source"] = val == "layer"
                        elif mk == "invert":
                            if p_idx == 1:
                                kw_u["diatonic"] = val == "diatonic"
                        elif mk == "time_scale":
                            if p_idx == 1:
                                kw_u["factor"] = float(val)
                        elif mk == "repeat":
                            if p_idx == 1:
                                kw_u["times"] = int(val)
                        elif mk == "humanize":
                            if p_idx == 1:
                                parts = val.split(",")
                                kw_u["timing"] = float(parts[0])
                                kw_u["vel"] = int(parts[1])
                            elif p_idx == 2:
                                kw_u["seed"] = int(val)
                        elif mk == "transpose":
                            if p_idx == 1:
                                kw_u["semitones"] = int(val)
                            elif p_idx == 2:
                                kw_u["diatonic"] = int(val)
                        if kw_u:
                            bd = self._ensure_editable_lab_board(ctx) or bd
                            self.run_command(
                                format_command("lab.fx_update", bd.id, block_id=str(blk["block_id"]), fx_id=str(mod["id"]), **kw_u),
                                ctx=ctx, toast=False,
                            )

                    return _on_sel

                for _pi in (1, 2, 3, 4):
                    nb.on_change(f"lab_fx_sel{_pi}_{slot_i}")(_make_sel_handler(_pi))

            _make_fx_slot_handlers(_si)

        # --- Inline Chords Editor Handlers (`SPEC-036`) ---

        @nb.on_change("lab_chd_prog")
        def _on_lab_chd_prog(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_chd_prog = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_chd_bars")
        def _on_lab_chd_bars(ctx: Any) -> None:
            self._lab_chd_bars = str(ctx.value("lab_chd_bars"))

        @nb.on_change("lab_chd_oct")
        def _on_lab_chd_oct(ctx: Any) -> None:
            self._lab_chd_oct = str(ctx.value("lab_chd_oct"))

        @nb.on_change("lab_chd_voicing")
        def _on_lab_chd_voicing(ctx: Any) -> None:
            self._lab_chd_voicing = str(ctx.value("lab_chd_voicing"))

        @nb.on_change("lab_chd_gate")
        def _on_lab_chd_gate(ctx: Any) -> None:
            self._lab_chd_gate = str(ctx.value("lab_chd_gate"))

        for _pid_btn, _prog_str in (
            ("btn_lab_chd_p1", "C | G | Am | F"),
            ("btn_lab_chd_p2", "Am | F | C | G"),
            ("btn_lab_chd_p3", "Dm7 | G7 | Cmaj7 | Cmaj7"),
        ):
            def _make_chd_preset(ps: str) -> Any:
                def _h(ctx: Any) -> None:
                    self._lab_chd_prog = ps
                    self._render_studio(ctx)
                return _h
            nb.on_click(_pid_btn)(_make_chd_preset(_prog_str))

        @nb.on_click("btn_lab_chd_create")
        def _on_lab_chd_create(ctx: Any) -> None:
            prog = self._lab_chd_prog.strip() or "Am | F | C | G"
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
            oct_v = int(self._lab_chd_oct or "3")
            gate_v = float(self._lab_chd_gate or "0.95")
            res = self.run_command(
                format_command("phrase.chords", prog, bars=bars_v, octave=oct_v, voicing=self._lab_chd_voicing, gate=gate_v),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                bd = self._ensure_editable_lab_board(ctx)
                if bd is not None and pid != bd.id:
                    r2 = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                    if r2.ok and r2.data.get("block_id"):
                        self._lab_selected_block_id = str(r2.data["block_id"])
                        self._lab_right_tab = "fx"
                        self._render_studio(ctx)

        @nb.on_click("btn_lab_chd_update")
        def _on_lab_chd_update(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            spid = str(blk.get("phrase_id") or "")
            if spid not in self.controller.graph:
                return
            src = self.controller.graph.get(spid)
            if not (src.is_derived and getattr(src.origin, "command", "") == "phrase.chords"):
                ctx.toast("Selected block source is not a Chord phrase")
                return
            prog = self._lab_chd_prog.strip() or "Am | F | C | G"
            raw_b = (self._lab_chd_bars or "auto").strip().lower()
            bars_v: float | str = "auto" if raw_b in ("", "auto", "none") else float(raw_b)
            self.run_command(
                format_command(
                    "phrase.edit_derivation",
                    spid,
                    progression=prog,
                    bars=bars_v,
                    octave=int(self._lab_chd_oct or "3"),
                    voicing=self._lab_chd_voicing,
                    gate=float(self._lab_chd_gate or "0.95"),
                ),
                ctx=ctx,
            )

        # --- Inline Euclidean Editor Handlers (`SPEC-036`) ---

        @nb.on_change("lab_euc_k")
        def _on_lab_euc_k(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_k = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_euc_n")
        def _on_lab_euc_n(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_n = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_euc_rot")
        def _on_lab_euc_rot(ctx: Any, ev: dict[str, Any]) -> None:
            self._lab_euc_rot = str(ev.get("value", ""))
            self._render_studio(ctx)

        @nb.on_change("lab_euc_step")
        def _on_lab_euc_step(ctx: Any) -> None:
            self._lab_euc_step = str(ctx.value("lab_euc_step"))

        @nb.on_change("lab_euc_bars")
        def _on_lab_euc_bars(ctx: Any) -> None:
            self._lab_euc_bars = str(ctx.value("lab_euc_bars"))

        @nb.on_change("lab_euc_pitch")
        def _on_lab_euc_pitch(ctx: Any) -> None:
            self._lab_euc_pitch = str(ctx.value("lab_euc_pitch"))

        def _parse_euc_params() -> tuple[int, int, int, float, float, int]:
            try:
                k_v = max(1, min(32, int(self._lab_euc_k.strip() or "5")))
            except ValueError:
                k_v = 5
            try:
                n_v = max(1, min(32, int(self._lab_euc_n.strip() or "8")))
            except ValueError:
                n_v = 8
            k_v = min(k_v, n_v)
            try:
                r_v = int(self._lab_euc_rot.strip() or "0") % max(1, n_v)
            except ValueError:
                r_v = 0
            st_v = float(self._lab_euc_step or "0.5")
            br_v = float(self._lab_euc_bars or "2")
            pt_v = int(self._lab_euc_pitch or "60")
            return k_v, n_v, r_v, st_v, br_v, pt_v

        @nb.on_click("btn_lab_euc_create")
        def _on_lab_euc_create(ctx: Any) -> None:
            k_v, n_v, r_v, st_v, br_v, pt_v = _parse_euc_params()
            res = self.run_command(
                format_command("phrase.euclidean", k_v, n_v, rot=r_v, step=st_v, bars=br_v, pitch=pt_v),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                bd = self._ensure_editable_lab_board(ctx)
                if bd is not None and pid != bd.id:
                    r2 = self.run_command(format_command("lab.add_block", bd.id, phrase=pid), ctx=ctx)
                    if r2.ok and r2.data.get("block_id"):
                        self._lab_selected_block_id = str(r2.data["block_id"])
                        self._lab_right_tab = "fx"
                        self._render_studio(ctx)

        @nb.on_click("btn_lab_euc_apply")
        def _on_lab_euc_apply(ctx: Any) -> None:
            bd = self._ensure_editable_lab_board(ctx)
            blk = self._lab_selected_block(bd)
            if bd is None or blk is None:
                ctx.toast("Select a Motif Block first")
                return
            k_v, n_v, r_v, st_v, br_v, pt_v = _parse_euc_params()
            res = self.run_command(
                format_command("phrase.euclidean", k_v, n_v, rot=r_v, step=st_v, bars=br_v, pitch=pt_v),
                ctx=ctx,
            )
            if res.ok and res.data.get("node"):
                pid = str(res.data["node"]["id"])
                _add_fx_to_sel(ctx, "rhythm", phrase_id=pid, mode="chord")

        @nb.on_click("btn_lab_euc_update")
        def _on_lab_euc_update(ctx: Any) -> None:
            bd = self._active_lab_board()
            blk = self._lab_selected_block(bd)
            if blk is None:
                return
            spid = str(blk.get("phrase_id") or "")
            if spid not in self.controller.graph:
                return
            src = self.controller.graph.get(spid)
            if not (src.is_derived and getattr(src.origin, "command", "") == "phrase.euclidean"):
                ctx.toast("Selected block source is not a Euclidean phrase")
                return
            k_v, n_v, r_v, st_v, br_v, pt_v = _parse_euc_params()
            self.run_command(
                format_command(
                    "phrase.edit_derivation",
                    spid,
                    k=k_v,
                    n=n_v,
                    rot=r_v,
                    step_beats=st_v,
                    bars=br_v,
                    pitch=pt_v,
                ),
                ctx=ctx,
            )

    def _render_phrase_lab(self, ctx: Any, vw: float, vh: float) -> None:
        """Render the focused `ƒ Lab` Piano-Roll Motif Board + Cut Tool + FX Rack & Editors (`SPEC-035` + `SPEC-036`)."""
        from core import bjorklund_pattern

        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph

        cx, cw = 12.0, max(760.0, vw - 24.0)
        board = self._active_lab_board()
        is_native_board = board is not None and board.is_derived and getattr(board.origin, "command", "") == "phrase.arrange"
        blocks = self._lab_blocks_for_node(board)
        sel_blk = self._lab_selected_block(board)

        # 1. Focused Motif Board Toolbar (`y = 52..88`) — NO Revolver Bar here!
        tb_y = 52.0
        tb_h = 36.0
        sc.rounded_rect(
            cx, tb_y, cw, tb_h, corner_radius=7.0,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        by = tb_y + 4.0
        bh = 28.0
        bx = cx + 6.0

        boards_list = self._lab_boards()
        board_opts = [(b.id, self._trunc(f"ƒ {_display_name(b)}", 122.0, 10.0)) for b in boards_list]
        if board is not None and not any(k == board.id for k, _ in board_opts):
            board_opts.insert(0, (board.id, self._trunc(f"♪ {_display_name(board)}", 122.0, 10.0)))
        if not board_opts:
            board_opts = [("", "(No boards)")]
        nb.dropdown("lab_board_sel", "", board_opts, value=board.id if board else "", rect=(bx, by, 152.0, bh))
        bx += 157.0

        nb.text_input(
            "lab_board_rename", "",
            value=_display_name(board) if board else "",
            placeholder="Board name...",
            rect=(bx, by, 108.0, bh),
        )
        bx += 113.0

        nb.button("btn_lab_new_board", "+ Board", accent=C.from_hex(0x0EA5E9), rect=(bx, by, 58.0, bh))
        bx += 66.0

        # Interactive Tool Mode (`↖ Sel` | `✂ Cut` — replaces fixed-midpoint Split!)
        is_cut = self._lab_tool == "cut"
        nb.button("btn_lab_tool_select", "↖ Sel", accent=C.from_hex(0x0284C7 if not is_cut else 0x1E293B), rect=(bx, by, 50.0, bh))
        nb.button("btn_lab_tool_cut", "✂ Cut", accent=C.from_hex(0xD97706 if is_cut else 0x1E293B), rect=(bx + 53.0, by, 54.0, bh))
        bx += 115.0

        is_dia = self._lab_pitch_mode == "diatonic"
        nb.button(
            "btn_lab_pitch_mode",
            "Pitch: Dia (Key)" if is_dia else "Pitch: Chr (st)",
            accent=C.from_hex(0x7C3AED if is_dia else 0x334155),
            rect=(bx, by, 102.0, bh),
        )
        bx += 108.0

        nb.dropdown(
            "lab_snap_sel", "Snap",
            [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4"), ("2.0", "1/2"), ("4.0", "1/1")],
            value=f"{self._lab_snap_beats}",
            rect=(bx, by, 84.0, bh),
        )
        bx += 90.0

        cur_bars = max(1.0, float(Decimal(str(board.payload.get("length_bars", 8)))) if board else 8.0)
        nb.button("btn_lab_bars_dec", "−b", accent=C.from_hex(0x334155), rect=(bx, by, 26.0, bh))
        sc.text(bx + 30.0, by + 7.0, f"{cur_bars:g}b", font_size=10.0, mono=True, color=C.from_hex(0xCBD5E1))
        nb.button("btn_lab_bars_inc", "+b", accent=C.from_hex(0x334155), rect=(bx + 58.0, by, 26.0, bh))
        bx += 90.0

        nb.button("btn_lab_zoom_out", "−", accent=C.from_hex(0x334155), rect=(bx, by, 24.0, bh))
        nb.button("btn_lab_zoom_in", "+", accent=C.from_hex(0x334155), rect=(bx + 27.0, by, 24.0, bh))

        is_pl_bd = self.is_playing and self.play_mode == "melody" and board is not None and self.selected_phrase_id == board.id
        nb.button(
            "btn_lab_play_board",
            "■ Stop" if is_pl_bd else "▶ Play Board",
            accent=C.from_hex(0xEF4444 if is_pl_bd else 0x22C55E),
            rect=(cx + cw - 98.0, by, 92.0, bh),
        )
        mode_hint = "✂ Click block to cut" if is_cut else (f"{len(blocks)} blk" if is_native_board else f"Preview ({len(blocks)} blk)")
        sc.text(
            cx + cw - 234.0, by + 7.0,
            mode_hint,
            font_size=9.5, mono=True, color=C.from_hex(0xFBBF24 if (is_cut or not is_native_board) else 0x38BDF8),
        )

        # 2. Three-Column Body (`Left Palette 200px` | `Center Piano-Roll Motif Board` | `Right Inspector 252px`)
        body_y = tb_y + tb_h + 8.0
        body_h = max(260.0, vh - body_y - 48.0)
        pal_w = 200.0
        insp_w = 252.0
        board_x = cx + pal_w + 8.0
        board_w = max(320.0, cw - pal_w - insp_w - 16.0)
        insp_x = board_x + board_w + 8.0

        # --- Left Searchable Motif Palette ---
        sc.rounded_rect(
            cx, body_y, pal_w, body_h, corner_radius=8.0,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x1E293B),
        )
        sc.text(cx + 10.0, body_y + 7.0, "Motif Palette", font_size=10.5, bold=True, color=C.from_hex(0x38BDF8))
        nb.text_input(
            "lab_pal_search", "",
            value=self._lab_pal_search,
            placeholder="Search phrases...",
            rect=(cx + 8.0, body_y + 25.0, pal_w - 16.0, 24.0),
        )
        qb_y = body_y + 54.0
        qb_w = (pal_w - 24.0) / 3.0
        nb.button("btn_lab_new_phrase", "+ Phr", accent=C.from_hex(0x0284C7), rect=(cx + 8.0, qb_y, qb_w, 22.0))
        nb.button("btn_lab_new_chords", "♫ Chd", accent=C.from_hex(0x10B981 if self._lab_right_tab == "chords" else 0x047857), rect=(cx + 12.0 + qb_w, qb_y, qb_w, 22.0))
        nb.button("btn_lab_new_euclid", "◎ Euc", accent=C.from_hex(0xA855F7 if self._lab_right_tab == "euclid" else 0x6D28D9), rect=(cx + 16.0 + qb_w * 2.0, qb_y, qb_w, 22.0))

        q_low = self._lab_pal_search.strip().lower()
        disallowed: set[str] = set()
        if is_native_board and board is not None:
            disallowed = {board.id} | set(g.downstream(board.id, recursive=True))
        pal_phrases = [
            p for p in self._phrases()
            if p.id not in disallowed
            and (not q_low or q_low in _display_name(p).lower() or q_low in p.id.lower())
        ]
        list_y = body_y + 82.0
        list_h = max(80.0, body_h - 88.0)
        row_h_p = 30.0
        max_rows_p = max(1, int(list_h // row_h_p))
        max_sc_p = max(0, len(pal_phrases) - max_rows_p)
        self._lab_pal_scroll = max(0, min(self._lab_pal_scroll, max_sc_p))
        sc.hit_region("lab_palette", cx, list_y, pal_w, list_h, capture_drag=False, capture_wheel=True)

        for ri, pnode in enumerate(pal_phrases[self._lab_pal_scroll : self._lab_pal_scroll + max_rows_p]):
            ry = list_y + ri * row_h_p
            is_der_p = pnode.is_derived
            sc.rounded_rect(
                cx + 6.0, ry + 1.0, pal_w - 12.0, row_h_p - 3.0, corner_radius=5.0,
                fill=C.from_hex(0x131B2E if is_der_p else 0x111827),
                border_width=0.9, border_color=C.from_hex(0x1E293B),
            )
            p_bars = float(Decimal(str(pnode.payload.get("length_bars", 4))))
            p_nc = len(pnode.payload.get("notes") or ())
            lbl_p = ("ƒ " if is_der_p else "") + _display_name(pnode)
            sc.text(
                cx + 11.0, ry + 4.0,
                self._trunc(lbl_p, pal_w - 64.0, 9.2, bold=False),
                font_size=9.2, color=C.from_hex(0xE2E8F0),
            )
            sc.text(
                cx + 11.0, ry + 16.0,
                f"{p_bars:g}b · {p_nc}n",
                font_size=8.0, mono=True, color=C.from_hex(0x64748B),
            )
            sc.hit_region(f"lab_pal_row:{pnode.id}", cx + 6.0, ry + 1.0, pal_w - 56.0, row_h_p - 3.0, capture_drag=False, cursor="pointer")

            pl_r = (cx + pal_w - 47.0, ry + 4.0, 18.0, 20.0)
            is_pl_p = self.is_playing and self.play_mode == "melody" and self.selected_phrase_id == pnode.id
            sc.rounded_rect(*pl_r, corner_radius=4.0, fill=C.from_hex(0xEF4444 if is_pl_p else 0x1E293B))
            sc.text(pl_r[0] + 5.0, pl_r[1] + 4.0, "■" if is_pl_p else "▶", font_size=8.5, color=C.from_hex(0xE2E8F0))
            sc.hit_region(f"lab_pal_play:{pnode.id}", *pl_r, capture_drag=False, cursor="pointer")

            add_r = (cx + pal_w - 26.0, ry + 4.0, 18.0, 20.0)
            sc.rounded_rect(*add_r, corner_radius=4.0, fill=C.from_hex(0x16A34A))
            sc.text(add_r[0] + 4.5, add_r[1] + 2.5, "+", font_size=11.5, bold=True, color=C.from_hex(0xF8FAFC))
            sc.hit_region(f"lab_pal_add:{pnode.id}", *add_r, capture_drag=False, cursor="pointer")

        if not pal_phrases:
            sc.text(cx + 12.0, list_y + 12.0, "No matching phrases.", font_size=9.5, mono=True, color=C.from_hex(0x64748B))

        # --- Center Focused Piano-Roll Motif Board + Compact Quick Strip ---
        strip_h = 34.0
        board_h = max(180.0, body_h - strip_h - 6.0)
        ts_str = str(board.payload.get("time_sig") or "4/4") if board is not None else "4/4"

        self._lab_board_out = draw_motif_board(
            sc,
            C,
            g,
            blocks,
            rect=(board_x, body_y, board_w, board_h),
            key_str=self._get_key(),
            length_bars=cur_bars,
            time_sig=ts_str,
            left_beat=self._lab_left_beat,
            px_per_beat=self._lab_px_per_beat,
            top_pitch=self._lab_top_pitch,
            selected_block_id=str(sel_blk["block_id"]) if sel_blk is not None else None,
            display_name_fn=_display_name,
            trunc_fn=self._trunc,
            tool_mode=self._lab_tool,
            cut_hover_beat=self._lab_cut_hover_beat,
            cut_hover_block_id=self._lab_cut_hover_block_id,
        )

        sy = body_y + board_h + 6.0
        sc.rounded_rect(
            board_x, sy, board_w, strip_h, corner_radius=6.0,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if sel_blk is None:
            sc.text(
                board_x + 10.0, sy + 10.0,
                "Click a Motif Block · Horiz: Move · Vert: Transpose (Chr/Shift=Dia) · Edge: Trim · C: ✂ Cut Tool · Alt+Drag: Dup",
                font_size=9.2, mono=True, color=C.from_hex(0x64748B),
            )
        else:
            spid = str(sel_blk.get("phrase_id") or "")
            s_lbl = _display_name(g.get(spid)) if spid in g else spid
            tr_v = int(sel_blk.get("transpose", 0) or 0)
            dia_v = int(sel_blk.get("diatonic_shift", 0) or 0)
            n_fx = len(sel_blk.get("fx") or ())
            info_s = f"{s_lbl} @b{float(sel_blk.get('start_beat', 0)):g}"
            if tr_v:
                info_s += f" {tr_v:+d}st"
            if dia_v:
                info_s += f" {dia_v:+d}d"
            if n_fx:
                info_s += f" · {n_fx}FX"
            sc.text(
                board_x + 10.0, sy + 10.0,
                self._trunc(info_s, max(90.0, board_w - 310.0), 9.8, bold=True),
                font_size=9.8, bold=True, color=C.from_hex(0x38BDF8),
            )
            is_mut = bool(sel_blk.get("mute", False))
            q_btns = [
                ("btn_lab_blk_dup", "Dup", 0x0284C7, 40.0),
                ("btn_lab_blk_dn12", "-8va", 0x334155, 38.0),
                ("btn_lab_blk_dn1", "−1", 0x334155, 28.0),
                ("btn_lab_blk_up1", "+1", 0x334155, 28.0),
                ("btn_lab_blk_up12", "+8va", 0x334155, 38.0),
                ("btn_lab_blk_mute", "M", 0xDC2626 if is_mut else 0x334155, 24.0),
                ("btn_lab_blk_src", "✎ Src", 0x475569, 48.0),
                ("btn_lab_blk_del", "×", 0x991B1B, 26.0),
            ]
            rx_s = board_x + board_w - 6.0
            for wid, lbl, acc, w in reversed(q_btns):
                rx_s -= w
                if rx_s >= board_x + 110.0:
                    nb.button(wid, lbl, accent=C.from_hex(acc), rect=(rx_s, sy + 4.0, w, 26.0))
                rx_s -= 4.0

        # --- Right `ƒ Lab` Inspector (`ƒ FX` Stack | `♫ Chd` Editor | `◎ Euc` Editor) ---
        sc.rounded_rect(
            insp_x, body_y, insp_w, body_h, corner_radius=8.0,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x1E293B),
        )
        tab_w = (insp_w - 20.0) / 3.0
        tab_y = body_y + 6.0
        nb.button("btn_lab_tab_fx", "ƒ FX", accent=C.from_hex(0x0284C7 if self._lab_right_tab == "fx" else 0x1E293B), rect=(insp_x + 6.0, tab_y, tab_w, 24.0))
        nb.button("btn_lab_tab_chords", "♫ Chd", accent=C.from_hex(0x10B981 if self._lab_right_tab == "chords" else 0x1E293B), rect=(insp_x + 10.0 + tab_w, tab_y, tab_w, 24.0))
        nb.button("btn_lab_tab_euclid", "◎ Euc", accent=C.from_hex(0xA855F7 if self._lab_right_tab == "euclid" else 0x1E293B), rect=(insp_x + 14.0 + tab_w * 2.0, tab_y, tab_w, 24.0))

        iy = tab_y + 30.0
        ix = insp_x + 8.0
        iw = insp_w - 16.0

        if self._lab_right_tab == "chords":
            # === Inline Chords Editor ===
            sc.text(ix, iy, "Chord Progression", font_size=10.0, bold=True, color=C.from_hex(0x34D399))
            nb.text_input("lab_chd_prog", "", value=self._lab_chd_prog, placeholder="Am | F | C | G or i | VI | III | VII", rect=(ix, iy + 16.0, iw, 26.0))
            pw_c = (iw - 8.0) / 3.0
            nb.button("btn_lab_chd_p1", "I-V-vi-IV", accent=C.from_hex(0x1E293B), rect=(ix, iy + 47.0, pw_c, 22.0))
            nb.button("btn_lab_chd_p2", "i-VI-III", accent=C.from_hex(0x1E293B), rect=(ix + pw_c + 4.0, iy + 47.0, pw_c, 22.0))
            nb.button("btn_lab_chd_p3", "ii-V-I", accent=C.from_hex(0x1E293B), rect=(ix + (pw_c + 4.0) * 2.0, iy + 47.0, pw_c, 22.0))

            hw = (iw - 6.0) / 2.0
            sc.text(ix, iy + 78.0, "Bars", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 78.0, "Octave", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            prog_n = count_progression_bars(self._lab_chd_prog)
            chd_bar_opts: list[tuple[str, str]] = [
                ("auto", f"Auto ({prog_n}b)"),
                ("1", "1 bar"),
                ("2", "2 bars"),
                ("3", "3 bars"),
                ("4", "4 bars"),
                ("5", "5 bars"),
                ("6", "6 bars"),
                ("7", "7 bars"),
                ("8", "8 bars"),
                ("9", "9 bars"),
                ("10", "10 bars"),
                ("12", "12 bars"),
                ("16", "16 bars"),
            ]
            if self._lab_chd_bars and not any(k == self._lab_chd_bars for k, _ in chd_bar_opts):
                chd_bar_opts.append((self._lab_chd_bars, f"{self._lab_chd_bars} bars"))
            nb.dropdown("lab_chd_bars", "", chd_bar_opts, value=self._lab_chd_bars, rect=(ix, iy + 92.0, hw, 26.0))
            nb.dropdown("lab_chd_oct", "", [("2", "Oct 2"), ("3", "Oct 3"), ("4", "Oct 4"), ("5", "Oct 5")], value=self._lab_chd_oct, rect=(ix + hw + 6.0, iy + 92.0, hw, 26.0))

            sc.text(ix, iy + 126.0, "Base Voicing", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 126.0, "Gate", font_size=9.0, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown(
                "lab_chd_voicing", "",
                [("close", "Close"), ("open", "Open"), ("drop2", "Drop2"), ("shell", "Shell"), ("power", "Power"), ("spread", "Spread")],
                value=self._lab_chd_voicing,
                rect=(ix, iy + 140.0, hw, 26.0),
            )
            nb.dropdown(
                "lab_chd_gate", "",
                [("0.5", "0.50"), ("0.8", "0.80"), ("0.95", "0.95"), ("1", "1.00")],
                value=self._lab_chd_gate,
                rect=(ix + hw + 6.0, iy + 140.0, hw, 26.0),
            )

            nb.button("btn_lab_chd_create", "✦ Create + Drop on Board", accent=C.from_hex(0x10B981), rect=(ix, iy + 178.0, iw, 28.0))
            sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
            can_upd_chd = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.chords"
            if can_upd_chd:
                nb.button("btn_lab_chd_update", "↻ Update Selected Chords", accent=C.from_hex(0x0284C7), rect=(ix, iy + 212.0, iw, 28.0))
            tip_y = iy + (252.0 if can_upd_chd else 218.0)
            if self._lab_chd_bars != "auto":
                try:
                    sel_b_num = float(self._lab_chd_bars)
                except ValueError:
                    sel_b_num = float(prog_n)
                if sel_b_num + 1e-6 < float(prog_n):
                    sc.text(
                        ix, tip_y,
                        f"⚠ Prog has {prog_n}b (truncates to {sel_b_num:g}b)\nSwitch Bars to Auto ({prog_n}b)!",
                        font_size=8.6, mono=True, color=C.from_hex(0xFBBF24),
                    )
                    tip_y += 28.0
            sc.text(
                ix, tip_y,
                "Tip: Stack 'Voicing/Oct' in ƒ FX\nto open/close/double ANY phrase!",
                font_size=8.8, mono=True, color=C.from_hex(0x64748B),
            )
            return

        if self._lab_right_tab == "euclid":
            # === Inline Euclidean Rhythm Editor ===
            sc.text(ix, iy, "Euclidean Rhythm E(k, n)", font_size=10.0, bold=True, color=C.from_hex(0xC084FC))
            tw3 = (iw - 12.0) / 3.0
            sc.text(ix, iy + 16.0, "Hits (k)", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + tw3 + 6.0, iy + 16.0, "Steps (n)", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + (tw3 + 6.0) * 2.0, iy + 16.0, "Rot", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.text_input("lab_euc_k", "", value=self._lab_euc_k, placeholder="5", rect=(ix, iy + 30.0, tw3, 25.0))
            nb.text_input("lab_euc_n", "", value=self._lab_euc_n, placeholder="8", rect=(ix + tw3 + 6.0, iy + 30.0, tw3, 25.0))
            nb.text_input("lab_euc_rot", "", value=self._lab_euc_rot, placeholder="0", rect=(ix + (tw3 + 6.0) * 2.0, iy + 30.0, tw3, 25.0))

            # Live Euclidean visual step pattern strip
            try:
                pk = max(1, min(32, int(self._lab_euc_k.strip() or "5")))
                pn = max(1, min(32, int(self._lab_euc_n.strip() or "8")))
                pk = min(pk, pn)
                pr = int(self._lab_euc_rot.strip() or "0") % pn
                pat = bjorklund_pattern(pk, pn, rotation=pr)
            except Exception:
                pat = [True, False, True, True, False, True, False, True]
            sc.rounded_rect(ix, iy + 62.0, iw, 26.0, corner_radius=5.0, fill=C.from_hex(0x090F1C), border_width=0.8, border_color=C.from_hex(0x1E293B))
            step_w = (iw - 12.0) / max(1, len(pat))
            dot_w = max(3.0, min(14.0, step_w - 2.0))
            for pi, hit_b in enumerate(pat):
                dx = ix + 6.0 + pi * step_w + (step_w - dot_w) * 0.5
                sc.rounded_rect(
                    dx, iy + 68.0, dot_w, 14.0, corner_radius=3.0,
                    fill=C.from_hex(0xC084FC if hit_b else 0x1E293B),
                )

            hw = (iw - 6.0) / 2.0
            sc.text(ix, iy + 96.0, "Step", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + hw + 6.0, iy + 96.0, "Bars", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown("lab_euc_step", "", [("0.25", "1/16"), ("0.5", "1/8"), ("1", "1/4")], value=self._lab_euc_step, rect=(ix, iy + 110.0, hw, 26.0))
            euc_bar_opts = [(str(b), f"{b} bar" if b == 1 else f"{b} bars") for b in (1, 2, 3, 4, 5, 6, 7, 8)]
            if self._lab_euc_bars and not any(k == self._lab_euc_bars for k, _ in euc_bar_opts):
                euc_bar_opts.append((self._lab_euc_bars, f"{self._lab_euc_bars} bars"))
            nb.dropdown("lab_euc_bars", "", euc_bar_opts, value=self._lab_euc_bars, rect=(ix + hw + 6.0, iy + 110.0, hw, 26.0))

            sc.text(ix, iy + 144.0, "Pitch", font_size=8.8, mono=True, color=C.from_hex(0x94A3B8))
            nb.dropdown(
                "lab_euc_pitch", "",
                [("60", "C4 (60)"), ("48", "C3 (48)"), ("36", "Kick (36)"), ("38", "Snare (38)"), ("42", "Hat (42)")],
                value=self._lab_euc_pitch,
                rect=(ix, iy + 158.0, iw, 26.0),
            )
            nb.button("btn_lab_euc_create", "✦ Create + Drop on Board", accent=C.from_hex(0xA855F7), rect=(ix, iy + 194.0, iw, 28.0))
            if sel_blk is not None:
                nb.button("btn_lab_euc_apply", "⚡ Apply Rhythm to Block", accent=C.from_hex(0x0284C7), rect=(ix, iy + 228.0, iw, 28.0))
            sel_src = g.get(str(sel_blk["phrase_id"])) if (sel_blk and str(sel_blk.get("phrase_id")) in g) else None
            can_upd_euc = sel_src is not None and sel_src.is_derived and getattr(sel_src.origin, "command", "") == "phrase.euclidean"
            if can_upd_euc:
                nb.button("btn_lab_euc_update", "↻ Update Selected Euclid", accent=C.from_hex(0x10B981), rect=(ix, iy + 262.0, iw, 28.0))
            return

        # === Tab 1: `ƒ FX` Stackable Block Transform Rack ===
        if sel_blk is None:
            sc.text(ix, iy + 8.0, "Select a Motif Block on the\nPiano Roll to build a stackable\nFX transform chain:", font_size=9.5, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix, iy + 64.0, "◈ Voicing / Octaves (all phrases)\n♫ Arpeggiate (pat/rate/oct/gate)\n⚡ Apply Rhythm (Euclidean/any)\n♯ Harmonize (layer / voice only)\n↕ Invert · ⇄ Retro · ×Time · ×Rep\n≈ Humanize · ±Transpose", font_size=8.8, mono=True, color=C.from_hex(0x64748B))
            return

        # Add FX selector + Add button
        nb.dropdown(
            "lab_fx_add_kind", "",
            [
                ("voicing", "◈ Voicing / Oct"),
                ("arp", "♫ Arpeggiate"),
                ("rhythm", "⚡ Apply Rhythm"),
                ("follow_chords", "♬ Follow Chords"),
                ("swing", "♪ Swing / Shuffle"),
                ("harmonize", "♯ Harmonize"),
                ("invert", "↕ Invert"),
                ("retrograde", "⇄ Retrograde"),
                ("time_scale", "× Time Scale"),
                ("repeat", "× Repeat N"),
                ("humanize", "≈ Humanize"),
                ("transpose", "± Transpose"),
            ],
            value=self._lab_fx_add_kind,
            rect=(ix, iy, iw - 54.0, 26.0),
        )
        nb.button("btn_lab_fx_add", "+ Add", accent=C.from_hex(0x0EA5E9), rect=(ix + iw - 50.0, iy, 50.0, 26.0))

        # Fast 1-click musical stack shortcuts
        qy = iy + 30.0
        q_items = [
            ("btn_lab_qfx_open", "+Voi", 0x0F766E),
            ("btn_lab_qfx_oct", "+Oct", 0x0369A1),
            ("btn_lab_qfx_arp", "+Arp", 0x6D28D9),
            ("btn_lab_qfx_rhy", "+Rhy", 0x9333EA),
            ("btn_lab_qfx_swg", "+Swg", 0xD97706),
            ("btn_lab_qfx_harm", "+Hrm", 0x4338CA),
        ]
        qw6 = (iw - 15.0) / 6.0
        for qi, (qwid, qlbl, qacc) in enumerate(q_items):
            nb.button(qwid, qlbl, accent=C.from_hex(qacc), rect=(ix + qi * (qw6 + 3.0), qy, qw6, 20.0))

        fx_list = list(sel_blk.get("fx") or ())
        rack_y = qy + 26.0
        rack_h = max(80.0, (body_y + body_h) - rack_y - 6.0)
        sc.hit_region("lab_fx_rack", insp_x, rack_y, insp_w, rack_h, capture_drag=False, capture_wheel=True)

        if not fx_list:
            sc.text(ix + 2.0, rack_y + 10.0, "No stacked FX yet.\nClick + Add or a preset above\nto stack Voicing, Arp, Rhythm...", font_size=9.0, mono=True, color=C.from_hex(0x64748B))
            return

        def _fx_card_h(m: Mapping[str, Any]) -> float:
            k_m = str(m.get("kind") or "")
            return 28.0 if k_m == "retrograde" else (80.0 if k_m in ("voicing", "arp") else 54.0)

        card_hs = [_fx_card_h(m) for m in fx_list]
        total_fx_h = sum(card_hs) + max(0, len(card_hs) - 1) * 6.0
        needs_scroll = total_fx_h > (rack_h - 4.0)
        avail_h = (rack_h - 28.0) if needs_scroll else (rack_h - 4.0)
        # Compute exact largest start index that still fills the bottom viewport cleanly
        max_fx_sc = 0
        if needs_scroll:
            acc_tail = 0.0
            for idx_b in range(len(card_hs) - 1, -1, -1):
                need_b = card_hs[idx_b] + (6.0 if acc_tail > 0.0 else 0.0)
                if acc_tail + need_b > avail_h and acc_tail > 0.0:
                    max_fx_sc = idx_b + 1
                    break
                acc_tail += need_b
            else:
                max_fx_sc = 0
            max_fx_sc = max(1, max_fx_sc)
        self._lab_fx_scroll = max(0, min(self._lab_fx_scroll, max_fx_sc))

        rhy_cands = self._lab_rhythm_phrase_candidates(board)
        rhy_opts = [(p.id, self._trunc(_display_name(p), 96.0, 9.0)) for p in rhy_cands] or [("", "(none)")]
        chd_cands = self._lab_chord_phrase_candidates(board)
        chd_opts = [(p.id, self._trunc(_display_name(p), 96.0, 9.0)) for p in chd_cands] or [("", "(none)")]

        kind_titles = {
            "voicing": ("◈ Voicing / Oct", 0x14B8A6),
            "arp": ("♫ Arpeggiate", 0x8B5CF6),
            "rhythm": ("⚡ Apply Rhythm", 0xA855F7),
            "follow_chords": ("♬ Follow Chords", 0x06B6D4),
            "swing": ("♪ Swing / Shuffle", 0xF59E0B),
            "harmonize": ("♯ Harmonize", 0x6366F1),
            "invert": ("↕ Invert", 0xEC4899),
            "retrograde": ("⇄ Retrograde", 0xD946EF),
            "time_scale": ("× Time Scale", 0xF59E0B),
            "repeat": ("× Repeat", 0xF97316),
            "humanize": ("≈ Humanize", 0x10B981),
            "transpose": ("± Transpose", 0x38BDF8),
        }

        card_w = iw - (8.0 if needs_scroll else 0.0)
        cur_y = rack_y
        hw_f = (card_w - 14.0) / 2.0
        shown_n = 0
        for slot_i, mod in enumerate(fx_list[self._lab_fx_scroll : self._lab_fx_scroll + 8]):
            mk = str(mod.get("kind") or "")
            mp = mod.get("params") or {}
            is_en = bool(mod.get("enabled", True))
            card_h = _fx_card_h(mod)
            if cur_y + card_h > rack_y + avail_h + 1.0 and shown_n > 0:
                break
            shown_n += 1

            title_s, accent_c = kind_titles.get(mk, (mk, 0x38BDF8))
            sc.rounded_rect(
                ix, cur_y, card_w, card_h, corner_radius=6.0,
                fill=C.from_hex(0x131C31 if is_en else 0x0B111F),
                border_width=1.0,
                border_color=C.from_hex(accent_c if is_en else 0x1E293B),
            )
            # Card header: `#N Title` + bypass `●`/`○` + `↑` + `↓` + `×`
            sc.text(
                ix + 6.0, cur_y + 6.0,
                f"{self._lab_fx_scroll + slot_i + 1}. {title_s}",
                font_size=9.2, bold=True, color=C.from_hex(0xF8FAFC if is_en else 0x64748B),
            )
            nb.button(f"btn_lab_fx_tog_{slot_i}", "●" if is_en else "○", accent=C.from_hex(0x22C55E if is_en else 0x334155), rect=(ix + card_w - 78.0, cur_y + 3.0, 18.0, 19.0))
            nb.button(f"btn_lab_fx_up_{slot_i}", "↑", accent=C.from_hex(0x1E293B), rect=(ix + card_w - 58.0, cur_y + 3.0, 17.0, 19.0))
            nb.button(f"btn_lab_fx_dn_{slot_i}", "↓", accent=C.from_hex(0x1E293B), rect=(ix + card_w - 39.0, cur_y + 3.0, 17.0, 19.0))
            nb.button(f"btn_lab_fx_del_{slot_i}", "×", accent=C.from_hex(0x7F1D1D), rect=(ix + card_w - 20.0, cur_y + 3.0, 17.0, 19.0))

            r1_y = cur_y + 26.0
            r2_y = cur_y + 52.0
            if mk == "voicing":
                oct_s = ",".join(str(x) for x in (mp.get("octaves") or [0]))
                oct_opts = [("0", "Oct: 0"), ("-1,0", "Oct: -1,0"), ("0,1", "Oct: 0,+1"), ("-1,0,1", "Oct: -1..+1"), ("-1", "Shift -8va"), ("1", "Shift +8va")]
                if not any(k == oct_s for k, _ in oct_opts):
                    oct_opts.insert(0, (oct_s, f"Oct: {oct_s}"))
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("keep", "Keep"), ("close", "Close"), ("open", "Open"), ("drop2", "Drop-2"), ("drop3", "Drop-3"), ("spread", "Spread"), ("inv1", "Inv 1↑"), ("inv2", "Inv 2↑"), ("inv_dn", "Inv ↓")],
                    value=str(mp.get("shape") or "keep"),
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(f"lab_fx_sel2_{slot_i}", "", oct_opts, value=oct_s, rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0))
                nb.dropdown(
                    f"lab_fx_sel3_{slot_i}", "",
                    [("0", "Bass: off"), ("-1", "Bass -1oct"), ("-2", "Bass -2oct")],
                    value=str(int(mp.get("bass_oct", 0) or 0)),
                    rect=(ix + 5.0, r2_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel4_{slot_i}", "",
                    [("0", "Top: off"), ("1", "Top +1oct")],
                    value=str(int(mp.get("top_oct", 0) or 0)),
                    rect=(ix + 9.0 + hw_f, r2_y, hw_f, 22.0),
                )
            elif mk == "arp":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("up", "Up"), ("down", "Down"), ("updown", "Up-Dn"), ("downup", "Dn-Up"), ("chord", "Chord"), ("random", "Rand")],
                    value=str(mp.get("pattern") or "up"),
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("0.125", "1/32"), ("0.25", "1/16"), ("0.5", "1/8"), ("1", "1/4")],
                    value=f"{float(mp.get('rate', 0.5)):g}",
                    rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel3_{slot_i}", "",
                    [("1", "1 oct"), ("2", "2 oct"), ("3", "3 oct")],
                    value=str(int(mp.get("octaves", 1) or 1)),
                    rect=(ix + 5.0, r2_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel4_{slot_i}", "",
                    [("0.5", "Gate 50%"), ("0.85", "Gate 85%"), ("1", "Gate 100%")],
                    value=f"{float(mp.get('gate', 0.85)):g}",
                    rect=(ix + 9.0 + hw_f, r2_y, hw_f, 22.0),
                )
            elif mk == "rhythm":
                cur_rp = str(mp.get("phrase_id") or "")
                nb.dropdown(f"lab_fx_sel1_{slot_i}", "", rhy_opts, value=cur_rp if any(k == cur_rp for k, _ in rhy_opts) else rhy_opts[0][0], rect=(ix + 5.0, r1_y, hw_f + 14.0, 22.0))
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("chord", "Chord"), ("arp_up", "Arp ↑"), ("arp_down", "Arp ↓"), ("bass", "Bass"), ("bass_oct", "Bass-8")],
                    value=str(mp.get("mode") or "chord"),
                    rect=(ix + 23.0 + hw_f, r1_y, hw_f - 14.0, 22.0),
                )
            elif mk == "swing":
                amt_v = round(float(mp.get("amount", 0.667) or 0.667), 3)
                amt_opts = [("0.55", "55% Light"), ("0.6", "60% Jazz"), ("0.667", "66% Boogie"), ("0.72", "72% Hard")]
                amt_s = min((k for k, _ in amt_opts), key=lambda k: abs(float(k) - amt_v))
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    amt_opts,
                    value=amt_s,
                    rect=(ix + 5.0, r1_y, hw_f + 10.0, 22.0),
                )
                gb_v = float(mp.get("grid_beats", 0.5) or 0.5)
                gb_opts = [("0.25", "1/16 Grid"), ("0.5", "1/8 Grid"), ("1.0", "1/4 Grid"), ("2.0", "1/2 Grid")]
                gb_s = min((k for k, _ in gb_opts), key=lambda k: abs(float(k) - gb_v))
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    gb_opts,
                    value=gb_s,
                    rect=(ix + 19.0 + hw_f, r1_y, hw_f - 10.0, 22.0),
                )
            elif mk == "follow_chords":
                cur_cp = str(mp.get("phrase_id") or "")
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    chd_opts,
                    value=cur_cp if any(k == cur_cp for k, _ in chd_opts) else chd_opts[0][0],
                    rect=(ix + 5.0, r1_y, hw_f + 14.0, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("root", "Root Shift"), ("snap_tones", "Snap Tones")],
                    value=str(mp.get("mode") or "root"),
                    rect=(ix + 23.0 + hw_f, r1_y, hw_f - 14.0, 22.0),
                )
            elif mk == "harmonize":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("3", "+3rd"), ("-3", "-3rd"), ("5", "+5th"), ("6", "+6th"), ("-6", "-6th"), ("8", "+8va"), ("-8", "-8va")],
                    value=str(int(mp.get("degree", 3) or 3)),
                    rect=(ix + 5.0, r1_y, hw_f - 12.0, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("layer", "Layer (1 Phr)"), ("only", "Voice Only")],
                    value="layer" if bool(mp.get("include_source", True)) else "only",
                    rect=(ix - 3.0 + hw_f, r1_y, hw_f + 12.0, 22.0),
                )
            elif mk == "invert":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("diatonic", "Diatonic (Key)"), ("chromatic", "Chromatic")],
                    value="diatonic" if bool(mp.get("diatonic", True)) else "chromatic",
                    rect=(ix + 5.0, r1_y, card_w - 10.0, 22.0),
                )
            elif mk == "time_scale":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("0.5", "×0.5 (2× Fast)"), ("0.75", "×0.75"), ("1.5", "×1.5"), ("2", "×2.0 (Half)")],
                    value=f"{float(mp.get('factor', 0.5)):g}",
                    rect=(ix + 5.0, r1_y, card_w - 10.0, 22.0),
                )
            elif mk == "repeat":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("2", "Repeat ×2"), ("3", "Repeat ×3"), ("4", "Repeat ×4")],
                    value=str(int(mp.get("times", 2) or 2)),
                    rect=(ix + 5.0, r1_y, card_w - 10.0, 22.0),
                )
            elif mk == "humanize":
                t_val = float(mp.get("timing", 0.02) or 0.02)
                feel_v = "0.01,6" if t_val <= 0.015 else ("0.04,18" if t_val >= 0.03 else "0.02,10")
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [("0.01,6", "Subtle"), ("0.02,10", "Medium"), ("0.04,18", "Loose")],
                    value=feel_v,
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [("42", "Seed 42"), ("7", "Seed 7"), ("19", "Seed 19"), ("99", "Seed 99")],
                    value=str(int(mp.get("seed", 42) or 42)),
                    rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0),
                )
            elif mk == "transpose":
                nb.dropdown(
                    f"lab_fx_sel1_{slot_i}", "",
                    [(str(s), f"{s:+d} st" if s else "0 st") for s in (-12, -7, -5, -2, -1, 0, 1, 2, 3, 5, 7, 12)],
                    value=str(int(mp.get("semitones", 0) or 0)),
                    rect=(ix + 5.0, r1_y, hw_f, 22.0),
                )
                nb.dropdown(
                    f"lab_fx_sel2_{slot_i}", "",
                    [(str(d), f"{d:+d} dia" if d else "0 dia") for d in (-7, -4, -2, -1, 0, 1, 2, 4, 7)],
                    value=str(int(mp.get("diatonic", 0) or 0)),
                    rect=(ix + 9.0 + hw_f, r1_y, hw_f, 22.0),
                )

            cur_y += card_h + 6.0

        if needs_scroll:
            # Visual right-edge scroll track + thumb
            tr_x = ix + card_w + 3.0
            tr_h = max(24.0, avail_h)
            sc.rounded_rect(tr_x, rack_y, 4.0, tr_h, corner_radius=2.0, fill=C.from_hex(0x1E293B))
            th_h = max(18.0, tr_h * min(1.0, shown_n / max(1, len(fx_list))))
            frac_s = self._lab_fx_scroll / max(1, max_fx_sc)
            th_y = rack_y + frac_s * max(0.0, tr_h - th_h)
            sc.rounded_rect(tr_x, th_y, 4.0, th_h, corner_radius=2.0, fill=C.from_hex(0x38BDF8))

            # Explicit compact bottom scroll strip (`↑` | `1–4 / 6` | `↓`)
            sb_y = body_y + body_h - 26.0
            nb.button(
                "btn_lab_fx_scroll_up", "↑",
                accent=C.from_hex(0x334155 if self._lab_fx_scroll > 0 else 0x1E293B),
                rect=(ix, sb_y, 34.0, 21.0),
            )
            sc.text(
                ix + 44.0, sb_y + 4.0,
                f"FX {self._lab_fx_scroll + 1}–{min(len(fx_list), self._lab_fx_scroll + shown_n)} / {len(fx_list)}",
                font_size=8.8, mono=True, color=C.from_hex(0x94A3B8),
            )
            nb.button(
                "btn_lab_fx_scroll_dn", "↓",
                accent=C.from_hex(0x334155 if self._lab_fx_scroll < max_fx_sc else 0x1E293B),
                rect=(ix + iw - 34.0, sb_y, 34.0, 21.0),
            )

    # --- Scoped Local Lineage View (with optional Full Graph toggle — `WRK-020`) ---

    def _render_canvas_home(self, ctx: Any, vw: float, vh: float) -> Any:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        stale_n, unused_n, unnamed_n = self._hygiene_counts()
        focal = self._focal_node()

        # Lineage Subbar
        sc.rounded_rect(
            12, 52, vw - 24, 36, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        for wid, lbl, acc, rect in [
            ("btn_back_editor", "← Back to Editor", 0x0284C7, (18.0, 56.0, 120.0, 28.0)),
            ("btn_refresh_stale", f"↻ Stale ({stale_n})", 0xA855F7, (144.0, 56.0, 108.0, 28.0)),
            ("btn_prune_unused", f"× Prune ({unused_n})", 0x64748B, (258.0, 56.0, 102.0, 28.0)),
        ]:
            nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        all_r = (368.0, 56.0, 154.0, 28.0)
        nb.toggle("chk_lineage_all", "Full Graph", value=self.lineage_show_all, rect=all_r)

        hid_r = (530.0, 56.0, 178.0, 28.0)
        nb.toggle(
            "chk_show_hidden",
            f"Hidden ({unnamed_n})",
            value=self.show_hidden_nodes,
            rect=hid_r,
        )

        # Native Gesso `Workspace` of semantic-zoom DAG cards (scoped to focal node's connected lineage by default!)
        ws = self.gesso.Workspace()
        if not self.lineage_show_all and focal is not None:
            sub_ids = (
                {focal.id}
                | set(g.upstream(focal.id, recursive=True, include_structural=True))
                | set(g.downstream(focal.id, recursive=True))
            )
            # Include persisted Phrase Mask provenance links (`tällä on tehty tämä`) in Local Lineage!
            mask_ref_f = str(focal.metadata.get("mask_phrase_id") or "").strip()
            if mask_ref_f and mask_ref_f in g:
                sub_ids.add(mask_ref_f)
            for pn in g.nodes(kind="phrase"):
                if str(pn.metadata.get("mask_phrase_id") or "").strip() == focal.id:
                    sub_ids.add(pn.id)
            nodes = [g.get(nid) for nid in g.topological_order(list(sub_ids)) if nid in g]
            scope_hint = f"Local Lineage of {_display_name(focal)} ({len(nodes)} connected nodes)"
        else:
            nodes = [
                n for n in g.nodes()
                if self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "score", "voice", "realization", "track", "mix_board")
            ]
            scope_hint = f"Full Project Graph ({len(nodes)} nodes)"
        sc.text(722, 63, scope_hint[:52], font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))

        depth_map: dict[str, int] = {}
        vis_set = {n.id for n in nodes}
        for nid in g.topological_order(list(vis_set)):
            ups = [u for u in g.upstream(nid, recursive=False, include_structural=True) if u in vis_set]
            depth_map[nid] = max((depth_map.get(u, 0) for u in ups), default=-1) + 1

        by_col: dict[int, list[Node]] = {}
        for n in nodes:
            by_col.setdefault(depth_map.get(n.id, 0), []).append(n)

        col_x_start: dict[int, float] = {}
        cur_x = 0.0
        for col in sorted(by_col.keys()):
            col_x_start[col] = cur_x
            n_sub = max(1, (len(by_col[col]) + 2) // 3)
            cur_x += n_sub * 340.0 + 70.0

        card_idx_by_id: dict[str, int] = {}
        selected_card_rect: tuple[float, float, float, float] | None = None
        queue_card_halos: list[tuple[float, float, float, float, str, int]] = []
        for col in sorted(by_col.keys()):
            for idx_in_col, n in enumerate(by_col[col]):
                sub_col = idx_in_col // 3
                row = idx_in_col % 3
                x = col_x_start[col] + sub_col * 340.0
                y = row * 255.0
                q_st = self.render_node_status(n.id)
                q_pos = self.render_queue_position(n.id) if q_st == "queued" else -1
                is_pending = n.kind == "realization" and bool(n.payload.get("pending"))
                stale = g.is_stale(n.id)
                is_sel = n.id == self.selected_entity_id
                status = "running" if q_st else ("fault" if stale else ("frozen" if n.is_derived else "running"))
                title_txt = f"▸ {_display_name(n)}" if is_sel else _display_name(n)
                cidx = ws.add_card(
                    n.id,
                    title_txt,
                    f"{n.kind} · {n.id}",
                    x, y, 300.0, 225.0,
                    status=status,
                )
                card_idx_by_id[n.id] = cidx
                if is_sel:
                    ws.add_badge(cidx, "★ SELECTED")
                    selected_card_rect = (x, y, 300.0, 225.0)
                ws.add_badge(cidx, n.kind)
                if n.is_derived:
                    ws.add_badge(cidx, "derived")
                if n.is_thawed:
                    ws.add_badge(cidx, "thawed")
                if q_st == "rendering":
                    ws.add_badge(cidx, "◌ RENDERING")
                    queue_card_halos.append((x, y, 300.0, 225.0, "rendering", 0))
                elif q_st == "queued":
                    ws.add_badge(cidx, f"↻ QUEUED #{q_pos}")
                    queue_card_halos.append((x, y, 300.0, 225.0, "queued", q_pos))
                elif is_pending:
                    ws.add_badge(cidx, "○ EMPTY")
                elif stale:
                    ws.add_badge(cidx, "STALE")
                tags = g.tags_for_node(n.id)
                if tags:
                    ws.add_metric(cidx, "TAG", ",".join(tags), C.from_hex(0x38BDF8))
                if n.kind == "decimal":
                    ws.add_metric(cidx, "VAL", f"{n.payload.get('value')} {n.payload.get('unit', '')}".strip(), C.from_hex(0xFBBF24))
                elif n.kind == "phrase":
                    ws.add_metric(cidx, "NOTES", str(len(n.payload.get("notes") or ())), C.from_hex(0x22C55E))
                    mid_doc = str(n.metadata.get("mask_phrase_id") or "").strip()
                    if mid_doc and mid_doc in g:
                        enf_tag = "Lock" if bool(n.metadata.get("mask_enforce", True)) else "Free"
                        ws.add_metric(cidx, "MASK", f"{_display_name(g.get(mid_doc))[:18]} ({enf_tag})", C.from_hex(0x10B981))
                ws.add_metric(cidx, "HASH", n.content_hash[:8], C.from_hex(0x94A3B8))

                # World-space hit_region enables right-clicking ANY card at any zoom/pan!
                sc.hit_region(f"card:{n.id}", x, y, 300.0, 225.0, space="world", capture_drag=False, cursor="pointer")

        # Draw world-space queue/rendering halos (`SPEC-023`) + active selection halo (`BUG-020`)
        sel_ov = self.gesso.ScreenCanvas()
        for qx, qy, qw, qh, qst, qpos in queue_card_halos:
            is_ren = qst == "rendering"
            h_fill = C(192, 132, 252, 34) if is_ren else C(56, 189, 248, 26)
            h_bdr = C.from_hex(0xC084FC if is_ren else 0x38BDF8)
            sel_ov.rounded_rect(
                qx - 5.0, qy - 5.0, qw + 10.0, qh + 10.0,
                corner_radius=13.0, fill=h_fill, border_width=2.5, border_color=h_bdr,
            )
            pill_lbl = "◌ RENDERING" if is_ren else f"↻ QUEUED #{qpos}"
            sel_ov.rounded_rect(qx + qw - 122.0, qy - 24.0, 114.0, 20.0, corner_radius=5.0, fill=C.from_hex(0x7C3AED if is_ren else 0x0369A1))
            sel_ov.text(qx + qw - 115.0, qy - 20.0, pill_lbl, font_size=10.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC))
        if selected_card_rect is not None:
            sx, sy, sw, sh = selected_card_rect
            sel_ov.rounded_rect(
                sx - 6.0, sy - 6.0, sw + 12.0, sh + 12.0,
                corner_radius=14.0,
                fill=C(56, 189, 248, 28),
                border_width=3.0,
                border_color=C.from_hex(0x38BDF8),
            )
            sel_ov.rounded_rect(
                sx + 10.0, sy - 24.0, 126.0, 20.0,
                corner_radius=5.0,
                fill=C.from_hex(0x0284C7),
            )
            sel_ov.text(
                sx + 18.0, sy - 20.0,
                "★ SELECTED",
                font_size=11.0, mono=True, bold=True,
                color=C.from_hex(0xF8FAFC),
            )
        ctx.patch_overlay("canvas_selection", sel_ov, space="world")

        # Draw Derivation edges (violet=rendering, sky=queued, amber=stale, cyan=fresh)
        for n in nodes:
            to_idx = card_idx_by_id.get(n.id)
            if to_idx is None:
                continue
            deriv_ups = set(g.upstream(n.id, recursive=False))
            nq = self.render_node_status(n.id)
            for up_id in deriv_ups:
                from_idx = card_idx_by_id.get(up_id)
                if from_idx is not None:
                    ec_hex = 0xC084FC if nq == "rendering" else (0x38BDF8 if nq == "queued" else (0xF59E0B if g.is_stale(n.id) else 0x38BDF8))
                    ws.add_edge(from_idx, to_idx, C.from_hex(ec_hex), 2.5)
            for ref_id in g.upstream(n.id, recursive=False, include_structural=True):
                if ref_id in deriv_ups:
                    continue
                from_idx = card_idx_by_id.get(ref_id)
                if from_idx is not None:
                    ws.add_edge(from_idx, to_idx, C.from_hex(0x6366F1), 1.8)
            # Persisted Phrase Mask documentation edge (`mask_phrase -> phrase`, emerald)
            if n.kind == "phrase":
                mid_doc = str(n.metadata.get("mask_phrase_id") or "").strip()
                if mid_doc and mid_doc != n.id and mid_doc in card_idx_by_id and mid_doc not in deriv_ups:
                    ws.add_edge(card_idx_by_id[mid_doc], to_idx, C.from_hex(0x10B981), 1.8)

        # Right-side Node Inspector (bottom clearance for minimap + Command Bar)
        iw = 304.0
        ix = vw - iw - 12.0
        iy = 96.0
        ih = max(230.0, vh - iy - 216.0)
        sc.rounded_rect(
            ix, iy, iw, ih, corner_radius=8,
            fill=C(15, 23, 42, 242), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(ix + 12, iy + 10, "Node Inspector", font_size=12.5, bold=True)
        sel = g.get(self.selected_entity_id) if (self.selected_entity_id and self.selected_entity_id in g) else None
        if sel is None:
            sc.text(ix + 12, iy + 38, "Click any card to inspect.", font_size=11.0, color=C.from_hex(0x94A3B8))
        else:
            sc.hit_region(f"node:{sel.id}", ix, iy, iw, 34.0, capture_drag=False)
            sel_title = _display_name(sel)
            if len(sel_title) > 30:
                sel_title = sel_title[:29] + "…"
            sc.text(ix + 12, iy + 34, sel_title, font_size=12.0, bold=True)
            sc.text(ix + 12, iy + 54, f"{sel.kind} · {sel.id} · #{sel.content_hash[:8]}", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
            sel_q = self.render_node_status(sel.id)
            sel_qpos = self.render_queue_position(sel.id) if sel_q == "queued" else -1
            mode_txt = (
                "Status: ◌ RENDERING..."
                if sel_q == "rendering"
                else (
                    f"Status: ↻ QUEUED (#{sel_qpos})"
                    if sel_q == "queued"
                    else f"Mode: {'mutable' if sel.is_editable else 'derived (immutable)'}"
                )
            )
            mode_col = 0xC084FC if sel_q == "rendering" else (0x38BDF8 if sel_q == "queued" else (0x22C55E if sel.is_editable else 0xF59E0B))
            sc.text(
                ix + 12, iy + 72,
                mode_txt,
                font_size=10.5, mono=True,
                color=C.from_hex(mode_col),
            )
            tags = g.tags_for_node(sel.id)
            sc.text(
                ix + 12, iy + 90,
                f"Tags: {', '.join(tags) if tags else '—'}",
                font_size=10.5, mono=True, color=C.from_hex(0xE2E8F0), max_width=iw - 24,
            )
            by = iy + 116.0
            buttons: list[tuple[str, str, int]] = [
                ("btn_insp_open_editor", f"▸ Open {sel.kind.replace('_', ' ').title()} Editor", 0x38BDF8),
                ("btn_insp_ctx_menu", "⋮ Node Actions Menu", 0x818CF8),
            ]
            if not sel.is_editable:
                buttons.append(("btn_insp_thaw", "Thaw Editable Copy", 0xF59E0B))
            if sel.is_derived:
                buttons.append(("btn_insp_recompute", "↻ Recompute Node", 0x0EA5E9))
            if sel.is_thawed:
                buttons.append(("btn_insp_detach", "Detach Thaw Origin", 0x6366F1))
            buttons.append(("btn_insp_delete", "× Delete Node", 0xEF4444))
            for wid, lbl, acc in buttons:
                if by + 30.0 > iy + ih - 6.0:
                    break
                r = (ix + 12.0, by, iw - 24.0, 28.0)
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=r)
                by += 34.0

        return ws

    # --- Live Desktop Launch ---

    def _meter_push_loop(self) -> None:
        tick = 0
        while not self._stop_meter_ev.is_set():
            tick += 1
            if self.is_playing and self.audio is not None:
                meters = self.audio.poll_meters()
                self.notebook.push_overlay("live_transport", self._build_transport_overlay(meters))
            if self.render_busy and (tick % 3 == 0):
                self.notebook.push_overlay("live_render", self._build_render_overlay())
            if self._wasm_live_dirty_voice_id is not None:
                try:
                    self.flush_wasm_live_recompute()
                except Exception:
                    pass
            if self._fx_pending_edits:
                try:
                    self.flush_fx_slider_edits()
                except Exception:
                    pass
            if self._live_audio_sync_dirty:
                try:
                    self.flush_live_audio_sync()
                except Exception:
                    pass
            if self._auto_sync_external:
                now = time.monotonic()
                if now - self._last_external_sync_check >= self._external_sync_interval_sec:
                    self._last_external_sync_check = now
                    try:
                        self.sync_external_changes(from_worker=True, push_ui=True)
                    except Exception:
                        pass
                if self.recorder.is_recording:
                    cur_sec = int(self.recorder.elapsed_sec)
                    if cur_sec != self._rec_last_sec_drawn:
                        self._rec_last_sec_drawn = cur_sec
                        self._push_notebook_update()
                elif self.recorder.is_exporting:
                    cur_pct = int(round(self.recorder.export_progress * 20.0))
                    if cur_pct != self._rec_last_sec_drawn:
                        self._rec_last_sec_drawn = cur_pct
                        self._push_notebook_update()
            self._stop_meter_ev.wait(1.0 / 30.0)

    def run(self) -> int:
        """Open the native Wayland/X11 Gesso studio window with live Gestate audio output."""
        if self.audio is not None and self.audio.backend == "headless":
            self.audio.start_output()
        self._meter_thread = threading.Thread(
            target=self._meter_push_loop, name="super-studio-meter-30hz", daemon=True
        )
        self._meter_thread.start()
        try:
            return int(self.notebook.show())
        finally:
            self.close()


def run_gesso_studio(project_dir: Path | str) -> int:
    with GessoStudioApp(project_dir, enable_audio=True, start_audio_device=True) as studio:
        return studio.run()
