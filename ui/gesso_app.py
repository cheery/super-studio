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

from .gesso import (
    GessoAudioMixin,
    GessoCartridgeBrowserMixin,
    GessoChromeMixin,
    GessoEditorHandlersMixin,
    GessoExtraEditorsMixin,
    GessoGestureDrawMixin,
    GessoInputHandlersMixin,
    GessoLabMixin,
    GessoMidiMicMixin,
    GessoMixHandlersMixin,
    GessoPhraseScoreMixin,
    GessoProcFxEditorMixin,
    GessoProjectsModalMixin,
    GessoRekeyModalMixin,
    GessoSamplerEditorMixin,
    GessoScoreRollMixin,
    GessoSongFormMixin,
    GessoTakeEditorMixin,
    GessoTrackComposeMixin,
    GessoTrackMixerMixin,
    GessoVariationsMixin,
    GessoZenTransportMixin,
)
from .gesso.app_lifecycle import GessoAppLifecycleMixin
from .gesso.shared import *  # noqa: F401,F403


class GessoStudioApp(
    GessoAppLifecycleMixin,
    GessoCartridgeBrowserMixin,
    GessoVariationsMixin,
    GessoAudioMixin,
    GessoEditorHandlersMixin,
    GessoMixHandlersMixin,
    GessoInputHandlersMixin,
    GessoChromeMixin,
    GessoProjectsModalMixin,
    GessoSamplerEditorMixin,
    GessoTakeEditorMixin,
    GessoZenTransportMixin,
    GessoExtraEditorsMixin,
    GessoTrackMixerMixin,
    GessoSongFormMixin,
    GessoRekeyModalMixin,
    GessoTrackComposeMixin,
    GessoPhraseScoreMixin,
    GessoGestureDrawMixin,
    GessoProcFxEditorMixin,
    GessoScoreRollMixin,
    GessoLabMixin,
    GessoMidiMicMixin,
):
    """Command-oriented Canvas-First Super Studio desktop UI on Gesso v3 + Gestate Audio."""

    def __init__(
        self,
        project_dir: Path | str,
        *,
        engines: Mapping[str, AudioEngine] | None = None,
        clean_starter: bool = False,
        enable_audio: bool = True,
        start_audio_device: bool = False,
        audio_fade_in: bool = True,
        initial_view: str = "editor",
        show_outliner: bool = True,
        auto_sync_external: bool = True,
        external_sync_interval_sec: float = 0.25,
    ) -> None:
        self.gesso = _import_gesso()
        self.controller = StudioApp(project_dir, engines=engines, clean_starter=clean_starter)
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
        self._outliner_newest_first: bool = self._load_outliner_sort_pref()
        self._outliner_collapsed: set[str] = set()
        self.lineage_show_all: bool = False
        self.lineage_sort_mode: str = "name"
        self._lineage_relayout_pending: bool = False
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
        self.phrase_view_mode: str = "piano"  # "piano" | "steps" | "score" | "draw"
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
        self._song_album_draft: str = ""
        self._song_notes_draft: str = ""
        self._init_projects_modal_state()
        self._init_cartridge_browser_state()
        self._init_zen_state()
        self._init_score_roll_state()
        self._init_track_compose_state()
        self._init_gesture_draw_state()
        self._init_song_form_state()
        self._init_rekey_modal_state()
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
        self._comp_chords: str = "I | V | vi | IV"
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
        self._warm_score_sig: tuple[Any, ...] | None = None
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
        self._tr_last_clip_click_id: str | None = None
        self._tr_last_clip_click_ts: float = 0.0
        self._tr_clipboard: dict[str, Any] | None = None
        self._tr_marquee: dict[str, float] | None = None
        self._tr_clip_src_id: str = ""
        self._tr_drag: dict[str, Any] | None = None
        self._tr_hscroll_drag: bool = False
        self._tr_vscroll_drag: bool = False
        self._tr_meter_bar_str: str = "5"
        self._tr_meter_change_ts: str = "3/4"
        self._tr_auto_preset: str = "fade_in"
        self._tr_shift_step: str = "4bar"
        self._curve_rect: tuple[float, float, float, float] = (212.0, 158.0, 1020.0, 426.0)
        self._curve_selected_pt: int | None = None
        self._curve_drag: dict[str, Any] | None = None
        self._cv_lfo_shape: str = "pulse"
        self._cv_lfo_rate: str = "1/16"
        self._cv_lfo_env: str = "flat"
        self._cv_lfo_smooth_ms: float = 4.0
        self._cv_lfo_lo: str = "-18"
        self._cv_lfo_hi: str = "0"
        self._cv_lfo_sync_cid: str = ""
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
        self._mon_mono: bool = False
        self._mon_laptop: bool = False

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
        self._lab_chd_prog: str = "I | V | vi | IV"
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
        self._lab_euc_meter: str = "auto"
        self._lab_board_out: MotifBoardRenderResult | None = None
        self._lab_drag: dict[str, Any] | None = None
        self._lab_vscroll_drag: bool = False
        self._lab_hscroll_drag: bool = False
        self._lab_last_click_blk: str | None = None
        self._lab_last_click_ts: float = 0.0
        self._lab_wheel_accum: float = 0.0

        # Single CommandBus backing all GUI gestures, Command Bar, and `.ss` transcripts
        self._init_live_io_state()
        self.bus = CommandBus(
            self.controller,
            view_hooks={
                **self._live_io_view_hooks(),
                "on_node_selected": self._hook_node_selected,
                "on_node_replaced": self._hook_node_replaced,
                "on_node_deleted": self._hook_node_deleted,
                "on_external_sync": self._hook_external_sync,
                "before_project_switch": self._guard_project_switch,
                "on_project_switched": self._hook_project_switched,
                "on_graph_changed": self._ensure_selections,
                "on_rendered": self._hook_rendered,
                "on_variation_ready": self._hook_variation_ready,
                "on_track_section": self._hook_track_section,
                "on_phrase_split": self._hook_phrase_split,
                "on_counterpoint_ready": self._hook_counterpoint_ready,
                "on_audio_transcribed": lambda d: self._focus_node(str(d.get("phrase_id") or ""), open_editor=True),
                "on_mixer_live_update": self._hook_mixer_live_update,
                "mixer_monitor": self._hook_mixer_monitor,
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
                "view_zen": self._set_zen_mode,
                "view_end_cue": self._set_end_cue_mode,
                "view_draft_inject": self._set_draft_inject,
                "view_score_mode": self._set_score_view_mode,
                "view_track_mode": self._set_track_view_mode,
                "view_track_harmony": self._set_track_harmony,
                "view_counterpoint": self._set_counterpoint_view,
                "view_phrase_context": self._set_phrase_context,
                "view_pin_track": self._set_pinned_track,
                "track_resync": self._resync_pinned_track,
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
        self._close_live_io()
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
            if res.verb not in (
                "transport.play",
                "transport.stop",
                "mic.devices",
                "mic.monitor",
                "mic.rec_start",
                "midi.ports",
                "midi.connect",
                "midi.preview",
                "midi.rec_start",
                "midi.note_on",
                "midi.note_off",
                "midi.cc",
            ):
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

    def _phrase_procedural_editor_mode(self, phrase: Node | None) -> str | None:
        """Return `'chords'` or `'euclid'` for live procedural chord/rhythm phrases (`SPEC-098`), else `None`."""
        if phrase is None or not phrase.is_derived or phrase.origin is None:
            return None
        cmd = str(getattr(phrase.origin, "command", "") or "")
        if cmd == "phrase.chords":
            return "chords"
        if cmd == "phrase.euclidean":
            return "euclid"
        if cmd == "phrase.arrange":
            return "board"
        return None

    def _hook_node_selected(self, node_id: str) -> None:
        if node_id not in self.controller.graph:
            return
        n = self.controller.graph.get(node_id)
        prev_phrase = self.selection_by_kind.get("phrase")
        self.selection_by_kind[n.kind] = n.id
        self.focal_node_id = n.id
        if n.kind == "phrase":
            proc_mode = self._phrase_procedural_editor_mode(n)
            switched = (n.id != prev_phrase) or (self.view_mode != "editor")
            if switched:
                if proc_mode == "chords":
                    self.phrase_view_mode = "chords"
                    if self.view_mode == "editor":
                        self._sync_harmony_state_from_node(n)
                        self._direct_proc_synced_sig = (n.id, n.content_hash)
                    else:
                        self._direct_proc_synced_sig = None
                    self._pr_synced_view_pid = n.id
                elif proc_mode == "euclid":
                    self.phrase_view_mode = "euclid"
                    if self.view_mode == "editor":
                        self._sync_euclid_state_from_node(n)
                        self._direct_proc_synced_sig = (n.id, n.content_hash)
                    else:
                        self._direct_proc_synced_sig = None
                    self._pr_synced_view_pid = n.id
                elif proc_mode == "board":
                    self.phrase_view_mode = "board"
                    self._lab_board_id = n.id
                    self._direct_proc_synced_sig = (n.id, n.content_hash)
                    self._pr_synced_view_pid = n.id
                elif self.phrase_view_mode in ("chords", "euclid", "board"):
                    saved_vm = str(n.payload.get("view_mode") or "piano").strip().lower()
                    self.phrase_view_mode = saved_vm if saved_vm in ("piano", "steps", "score", "draw") else "piano"
            if n.id != prev_phrase:
                self.selected_note_index = None
                self.pr_left_beat = -self._phrase_lead_beats(n)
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
        self.notebook.ctx.patch_overlay("live_render", self._build_render_overlay(), z_layer=5)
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
        is_native_bd = bd is not None and bd.is_derived and getattr(bd.origin, "command", "") == "phrase.arrange"
        blk = self._lab_selected_block(bd) if is_native_bd else None
        spid = str(blk.get("phrase_id") or "") if blk else ""
        src = self.controller.graph.get(spid) if (spid and spid in self.controller.graph) else None
        if src is not None and src.is_derived and getattr(src.origin, "command", "") == "phrase.chords":
            self._sync_harmony_state_from_node(src)
        else:
            self._ensure_harmony_ui_state()
            self._lab_chd_use_local_key = False
            if is_native_bd:
                self._sync_lab_editors_from_selected_block()
        self._sync_shell_policy()

    def _focus_node(self, node_id: str, open_editor: bool = True) -> None:
        """Revolver focus: chamber `node_id` under its kind, set `focal_node_id`, and open its Kind Editor."""
        self._context_menu = None
        if node_id not in self.controller.graph:
            return
        if open_editor:
            self.view_mode = "editor"
        else:
            self.view_mode = "canvas"
        self._hook_node_selected(node_id)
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
        tm = getattr(self, "_live_track_tempo_map", None)
        if tm is not None and not getattr(tm, "is_constant", True):
            t0, t1 = float(tm.beat_to_sec(b0)), float(tm.beat_to_sec(b1))
        else:
            spb = 60.0 / max(30.0, float(self._get_bpm()))
            t0, t1 = b0 * spb, b1 * spb
        f0 = max(0, min(mx - 1, int(round(t0 * sr))))
        f1 = max(f0 + max(1, int(0.05 * sr)), int(round(t1 * sr)))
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
        if mid == "__track_context__":
            self.pr_mask_phrase_id = mid
            self.pr_mask_enforce = bool(p.metadata.get("mask_enforce", True))
            return self._build_track_context_mask_node(p)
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


def run_gesso_studio(project_dir: Path | str, *, clean_starter: bool = True) -> int:
    with GessoStudioApp(project_dir, clean_starter=clean_starter, enable_audio=True, start_audio_device=True) as studio:
        return studio.run()
