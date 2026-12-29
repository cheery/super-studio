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
    GessoInputHandlersMixin,
    GessoLabMixin,
    GessoMidiMicMixin,
    GessoMixHandlersMixin,
    GessoPhraseScoreMixin,
    GessoProjectsModalMixin,
    GessoSamplerEditorMixin,
    GessoScoreRollMixin,
    GessoTakeEditorMixin,
    GessoTrackComposeMixin,
    GessoTrackMixerMixin,
    GessoVariationsMixin,
    GessoZenTransportMixin,
)
from .gesso.shared import *  # noqa: F401,F403


class GessoStudioApp(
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
    GessoTrackComposeMixin,
    GessoPhraseScoreMixin,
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
        self._init_projects_modal_state()
        self._init_cartridge_browser_state()
        self._init_zen_state()
        self._init_score_roll_state()
        self._init_track_compose_state()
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

    def _hook_node_selected(self, node_id: str) -> None:
        if node_id not in self.controller.graph:
            return
        n = self.controller.graph.get(node_id)
        prev_phrase = self.selection_by_kind.get("phrase")
        self.selection_by_kind[n.kind] = n.id
        self.focal_node_id = n.id
        if n.kind == "phrase" and n.id != prev_phrase:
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
                or self.selection_by_kind.get("track")
                or self.selection_by_kind.get("voice")
                or self.selection_by_kind.get("mix_board")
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
            items.extend(self._midi_learn_context_items_for_decimal(node))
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
            items.append((f"× Delete Node (+{len(deps)} deps)" if deps else "× Delete Node", format_command("node.delete", nid, cascade=bool(deps) or None), 0xEF4444))
        elif node.kind == "phrase":
            items.append(("♪ Open Editor", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("→ Continue New Phrase", format_command("phrase.continue", nid, open=True), 0x0EA5E9))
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
            items.append(("≡ Split Voices", format_command("phrase.split_voices", nid), 0x6366F1))
            items.append(("⇄ Counterpoint (Contrary)", format_command("phrase.counterpoint", nid), 0x0D9488))
            items.append(("Repeat ×2", format_command("phrase.repeat", nid, times=2), 0x6366F1))
            items.append(("Detect Key → #key", format_command("key.detect", nid, bind=True), 0x818CF8))
            items.extend(self._build_phrase_track_context_items(node))
            items.append(("⬇ Export MIDI (.mid)", format_command("export.midi", nid), 0x16A34A))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            items.append((f"× Delete Phrase (+{len(deps)} deps)" if deps else "× Delete Phrase", format_command("node.delete", nid, cascade=bool(deps) or None), 0xEF4444))
        elif node.kind == "score":
            items.append(("♬ Open Partituuri", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("✦ Render → Track", format_command("score.to_track", nid, seed=self.seed_value, **{"async": True}), 0xA855F7))
            items.append(("⬇ Export MIDI (.mid)", format_command("export.midi", nid), 0x16A34A))
            items.append(("⬇ Export MusicXML", format_command("export.musicxml", nid), 0x0284C7))
            items.append(("⬇ Export Sheet PDF", format_command("export.pdf", nid), 0x7C3AED))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Score (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Score", format_command("node.delete", nid), 0xEF4444))
        elif node.kind == "realization":
            items.extend(self._build_track_clip_context_items(node))
            items.append(("◉ Open Take Inspector", format_command("view.focus", nid, open_editor=True), 0x38BDF8))
            items.append(("◈ Slice to Sampler", format_command("sampler.from_take", nid), 0x06B6D4))
            items.append(("♪ Audio → Phrase (MIDI)", format_command("audio.to_phrase", nid, open=True), 0xA855F7))
            if node.is_derived and hasattr(node.origin, "inputs") and "voice" in node.origin.inputs:
                cur_vid = str((node.origin.inputs.get("voice") or ("",))[0])
                other_vs = [vn for vn in self._voices() if vn.id != cur_vid][:4]
                for vn in other_vs:
                    items.append((
                        f"♪ Voice → {_display_name(vn)[:18]}",
                        format_command("take.set_voice", nid, vn.id, **{"async": True}),
                        0x10B981,
                    ))
            if node.is_derived:
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Take (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Take", format_command("node.delete", nid), 0xEF4444))
        else:
            if node.kind == "track":
                items.extend(self._build_track_empty_context_items(node))
                items.append(("⬇ Export MIDI (.mid)", format_command("export.midi", nid), 0x16A34A))
                items.append(("⬇ Export MusicXML", format_command("export.musicxml", nid), 0x0284C7))
                items.append(("⬇ Export Sheet PDF", format_command("export.pdf", nid), 0x7C3AED))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid, rebind_tags=True), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid, **{"async": True}), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            items.append((f"× Delete Node (+{len(deps)} deps)" if deps else "× Delete Node", format_command("node.delete", nid, cascade=bool(deps) or None), 0xEF4444))
        ins_at = (
            max(0, len(items) - 2)
            if node.kind == "decimal"
            else (1 if (items and "Open " in items[0][0]) else 0)
        )
        items.insert(ins_at, ("✦ Duplicate as New", format_command("node.duplicate", nid), 0x10B981))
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
        row_step = 28.0 if len(vis_items) > 12 else 32.0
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


    # --- Event Wiring (100% CommandBus-Driven) ---

    def _wire_notebook_handlers(self) -> None:
        nb = self.notebook
        self._wire_editor_handlers(nb)
        self._wire_sampler_handlers(nb)
        self._wire_mix_handlers(nb)
        self._wire_input_handlers(nb)
        self._wire_projects_modal_handlers(nb)
        self._wire_cartridge_browser_handlers(nb)
        self._wire_zen_handlers(nb)
        self._wire_live_io_handlers(nb)
        self._wire_variation_handlers(nb)
        self._wire_track_compose_handlers(nb)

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
            ctx.patch_overlay("live_render", self._build_render_overlay(), z_layer=5)
        else:
            ctx.patch_overlay("live_render", [], z_layer=5)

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

        # #key chip: split Root (`top_key_sel`) + Mode (`top_mode_sel`) selector (`WRK-085`)
        self._render_topbar_key_controls(ctx, C)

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

        # Project Switcher (`◫ Proj`), 1-Click Export (`⬇ Export`), and Song Notes (`¶`) (`WRK-051`)
        # Keep `?` (`vw-210`), `↶ Undo` (`vw-176`), and `↷ Redo` (`vw-92`) at their exact canonical coordinates.
        right_edge = vw - 216.0
        avail_mid = max(96.0, right_edge - 892.0)
        if avail_mid < 140.0:
            proj_w, proj_lbl = 38.0, "◫"
            exp_w, exp_lbl = 38.0, "⬇"
        elif avail_mid < 200.0:
            proj_w, proj_lbl = 58.0, "◫ Proj"
            exp_w, exp_lbl = 56.0, "⬇ Exp"
        else:
            proj_w, proj_lbl = 68.0, "◫ Proj"
            exp_w, exp_lbl = 72.0, "⬇ Export"
        nb.button(
            "btn_open_projects",
            proj_lbl,
            accent=C.from_hex(0x0284C7 if self.show_projects_modal else 0x334155),
            rect=(892.0, 11.0, proj_w, 28.0),
        )
        nb.button(
            "btn_open_export",
            exp_lbl,
            accent=C.from_hex(0x16A34A if self.show_export_modal else 0x1E3A5F),
            rect=(892.0 + proj_w + 4.0, 11.0, exp_w, 28.0),
        )

        song_title_val = self._get_song_title()
        song_notes_val = self._get_song_notes()
        has_song_meta = bool(song_title_val or song_notes_val)
        song_x = 892.0 + proj_w + 4.0 + exp_w + 4.0
        song_w = max(24.0, min(156.0, right_edge - song_x))
        song_lbl = (
            "¶"
            if song_w < 54.0
            else self._trunc(f"¶ {song_title_val}" if song_title_val else "¶ Notes", song_w - 12.0, 10.0)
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
        elif self.show_projects_modal:
            self._render_projects_modal(ctx, vw, vh)
        elif self.show_cartridge_browser or self.show_inst_modal:
            self._render_cartridge_or_inst_modal(ctx, vw, vh)
        elif self.show_export_modal:
            self._render_export_modal(ctx, vw, vh)
        elif self.show_midi_modal:
            self._render_midi_modal(ctx, vw, vh)
        elif self.show_mic_modal:
            self._render_mic_modal(ctx, vw, vh)
        elif self.show_song_info:
            self._render_song_info_modal(ctx, vw, vh)
        elif self.show_help:
            self._render_help_card(ctx, vw, vh)
        elif self.show_cp_modal:
            self._render_cp_modal(ctx, vw, vh)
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

        if self._lineage_relayout_pending:
            nb.preserve_geometry = False
            self._lineage_relayout_pending = False
        else:
            nb.preserve_geometry = True

        return ws

    # --- Live Desktop Launch ---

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


def run_gesso_studio(project_dir: Path | str, *, clean_starter: bool = True) -> int:
    with GessoStudioApp(project_dir, clean_starter=clean_starter, enable_audio=True, start_audio_device=True) as studio:
        return studio.run()
