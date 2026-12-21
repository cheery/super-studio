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

from decimal import Decimal
import math
import os
from pathlib import Path
import queue
import random
import sys
import threading
import time
from typing import Any, Mapping

from core import Node
from engine.audio_io import read_audio_file
from engine.finnish import align_lyrics_to_notes, syllabify_text, text_to_ipa
from engine.live_audio import LiveAudioEngine
from engine.protocol import AudioEngine
from engine.stem_engine import DEFAULT_STEM_MODEL_REF
from engine.stem_planner import STEM_INSTRUMENTS, resolve_stem_instrument
from .commands import CommandBus, CommandResult, forced_role_for_engine, format_command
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

MIN_PITCH = 36  # C2 (baritone / bass / cello friendly — BUG-017)
MAX_PITCH = 88  # E6
DEFAULT_VIEW_TOP_PITCH = 76  # E5
VISIBLE_PITCH_ROWS = 24
KEY_RAIL_W = 52.0
PR_HEADER_H = 28.0
PR_HSCROLL_H = 12.0
PR_WHEEL_THRESHOLD = 0.65
PR_ZOOM_MIN = 24.0
PR_ZOOM_MAX = 120.0
OUTLINER_W = 192.0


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


def _rects_intersect(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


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
        self.lineage_show_all: bool = False
        self.focal_node_id: str | None = None
        self.selection_by_kind: dict[str, str] = {}
        self.selected_seed_node_id: str | None = None
        self.selected_note_index: int | None = None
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
        self.show_hidden_nodes: bool = False
        self.show_transcript: bool = False
        self._cmd_input: str = ""

        # Floating universal right-click NodeContextMenu state
        # `{"node_id": str, "items": ..., "replace_opts": ..., "actions_y": float, "rect": (x,y,w,h)}`
        self._context_menu: dict[str, Any] | None = None
        self._ctx_rename_val: str = ""
        self._ctx_replace_target: str = ""

        self.is_playing: bool = False
        self.play_mode: str = "melody"  # "melody" | "realization"
        self.status_message: str = "Saved"
        self.render_busy: bool = False
        self.render_status: str = "Idle"
        self._render_started_at: float = 0.0
        self._render_job_desc: str = ""

        # Active Piano Roll drag state
        self._pr_drag: dict[str, Any] | None = None
        self._pr_rect: tuple[float, float, float, float] = (12.0, 124.0, 840.0, 510.0)
        self._last_render_error: str | None = None

        # Serialized background render queue (enforces Trap T06: max 1 GPU render at a time)
        self._render_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._render_thread = threading.Thread(
            target=self._render_worker_loop, name="super-studio-render-worker", daemon=True
        )
        self._render_thread.start()

        # Optional 30 Hz live transport/meter push thread (started only in interactive `run()`)
        self._stop_meter_ev = threading.Event()
        self._meter_thread: threading.Thread | None = None

        # Single CommandBus backing all GUI gestures, Command Bar, and `.ss` transcripts
        self.bus = CommandBus(
            self.controller,
            view_hooks={
                "on_node_selected": self._hook_node_selected,
                "on_node_replaced": self._hook_node_replaced,
                "on_node_deleted": self._hook_node_deleted,
                "on_graph_changed": self._ensure_selections,
                "on_rendered": self._hook_rendered,
                "enqueue_render": self._hook_enqueue_render,
                "transport_play": lambda mode="melody": self._start_playback(mode=mode),
                "transport_stop": self.stop_playback,
                "view_canvas": self._switch_to_canvas,
                "view_focus": self._focus_node,
                "focus_kind": self._focus_kind,
                "view_zoom": self._set_zoom,
                "view_snap": self._set_snap,
                "view_seed": self._set_seed,
                "view_select_voice": self._set_voice,
                "view_toggle_hidden": self._set_show_hidden,
                "view_toggle_outliner": self._set_show_outliner,
            },
        )

        self._ensure_selections()

        self.notebook = self.gesso.Notebook(
            title=f"Super Studio — {self.controller.project_dir.name}",
            background=self.gesso.Color.from_hex(0x0B1020),
            camera=self.gesso.Camera((340.0, 220.0), 0.72),
            shell_policy=self._policy_for_view(self.view_mode),
        )
        self._wire_notebook_handlers()

    @property
    def active_lens(self) -> str:
        """Backward-compatible alias (`'graph'` <-> `'canvas'`, `'composer'` <-> `'editor'`)."""
        return "graph" if self.view_mode == "canvas" else "composer"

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
        self._stop_meter_ev.set()
        self._render_queue.put(None)
        if self._meter_thread is not None:
            self._meter_thread.join(timeout=1.0)
            self._meter_thread = None
        if self.audio is not None:
            self.audio.close()
            self.audio = None

    def __enter__(self) -> "GessoStudioApp":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # --- Command Execution & View Hooks ---

    def run_command(self, line: str, *, ctx: Any | None = None, toast: bool = True) -> CommandResult:
        res = self.bus.execute(line)
        self._ensure_selections()
        if res.ok:
            self.status_message = "Saved" if res.verb not in ("transport.play", "transport.stop") else res.summary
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

    def _hook_node_deleted(self, node_id: str) -> None:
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
        self.render_status = "Anchored (cached)" if self._anchor_hit else "Ready"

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
        voice = self.controller.graph.get(voice_id) if voice_id in self.controller.graph else None
        eng_lbl = engine_id or (str(voice.payload.get("engine_id", "auto")) if voice else "auto")
        v_lbl = _display_name(voice) if voice else voice_id
        self.render_busy = True
        self._render_started_at = time.monotonic()
        self._render_job_desc = f"{v_lbl} ({eng_lbl})"
        self.render_status = f"Rendering {self._render_job_desc}..."
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_render", self._build_render_overlay())
        self._render_queue.put(job)

    def _switch_to_canvas(self) -> None:
        self._context_menu = None
        self.view_mode = "canvas"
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

    def _set_snap(self, snap_beats: float) -> None:
        self.snap_beats = max(0.0625, float(snap_beats))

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

    def _set_voice(self, voice_id: str) -> None:
        if voice_id in self.controller.graph:
            self.selected_voice_id = voice_id
            self._sync_render_anchor()

    def _sync_render_anchor(self) -> None:
        """Ship-anchor resolution: snap `selected_realization_id` to any existing clip for `(phrase, voice, seed)`."""
        if not self.selected_phrase_id or not self.selected_voice_id:
            self.selected_realization_id = None
            self._anchor_hit = False
            return
        g = self.controller.graph
        if self.selected_phrase_id not in g or self.selected_voice_id not in g:
            self.selected_realization_id = None
            self._anchor_hit = False
            return
        anchored = self.controller.resolve_render_anchor(
            self.selected_phrase_id, self.selected_voice_id, seed=self.seed_value
        )
        if anchored is not None:
            self.selected_realization_id = anchored.id
            self._anchor_hit = True
        else:
            self.selected_realization_id = None
            self._anchor_hit = False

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
            idle_fps=30 if (is_canvas or self.is_playing or self.render_busy) else 0,
        )

    def _phrases(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="phrase"))

    def _voices(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="voice"))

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
        for kind in ("phrase", "voice", "track", "mix_board"):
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
                items.append(("↻ Recompute", format_command("node.recompute", nid), 0x0EA5E9))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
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
            items.append(("Detect Key → #key", format_command("key.detect", nid, bind=True), 0x818CF8))
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
            deps = self.controller.graph.downstream(nid, recursive=True)
            if deps:
                items.append((f"× Delete Phrase (+{len(deps)} deps)", format_command("node.delete", nid, cascade=True), 0xEF4444))
            else:
                items.append(("× Delete Phrase", format_command("node.delete", nid), 0xEF4444))
        else:
            if node.is_derived:
                items.append(("Thaw Editable Copy", format_command("node.thaw", nid, rebind_tags=True), 0xF59E0B))
                items.append(("↻ Recompute", format_command("node.recompute", nid), 0x0EA5E9))
            if node.is_thawed:
                items.append(("Detach Origin", format_command("node.detach", nid), 0x818CF8))
            items.append(("◈ Focus in Canvas", format_command("view.focus", nid, open_editor=False), 0x64748B))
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
        mh = actions_y + len(items) * 32.0 + 8.0
        mx = max(8.0, min(screen_x, vw - mw - 8.0))
        my = max(44.0, min(screen_y, vh - mh - 42.0))
        self._context_menu = {
            "node_id": node_id,
            "items": items,
            "replace_opts": replace_opts,
            "actions_y": actions_y,
            "rect": (mx, my, mw, mh),
        }

    def close_context_menu(self) -> None:
        self._context_menu = None

    # --- Audio Playback & Live Overlay ---

    def _sync_audio_for_melody(self) -> None:
        if self.audio is None:
            return
        phrase = self._active_phrase()
        if phrase is None:
            return
        raw_notes = list(phrase.payload.get("notes") or [])
        norm_notes = [
            {
                "start_beat": float(nt.get("start_beat", 0.0)),
                "duration_beats": _note_dur(nt),
                "pitch": float(nt.get("pitch", 60)),
                "velocity": float(nt.get("velocity", 96)) / 127.0,
            }
            for nt in raw_notes
        ]
        bpm = self._get_bpm()
        length_bars = float(phrase.payload.get("length_bars", 4.0))
        loop_sec = length_bars * 4.0 * 60.0 / max(30.0, bpm)
        self.audio.publish_scene(notes=norm_notes, bpm=bpm, start_frame=0)
        self.audio.set_loop(0, int(round(loop_sec * self.audio.sample_rate)))

    def _start_playback(self, *, mode: str = "melody") -> None:
        self.play_mode = mode
        if self.audio is not None:
            if mode == "realization" and self.selected_realization_id:
                rn = self.controller.graph.get(self.selected_realization_id)
                sha = str(rn.payload.get("audio_sha256", ""))
                if self.controller.blob_store.has(sha):
                    wav_path = self.controller.blob_store.path_for(sha)
                    pcm, _sr = read_audio_file(wav_path)
                    self.audio.publish_scene(channels=[{"key": "take", "audio": pcm}], start_frame=0)
                    self.audio.set_loop(0, len(pcm))
                else:
                    self._sync_audio_for_melody()
            else:
                self._sync_audio_for_melody()
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
        self.is_playing = True
        self._sync_shell_policy()
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())

    def toggle_playback(self, *, mode: str = "melody") -> None:
        if self.is_playing:
            self.run_command("transport.stop", toast=False)
        else:
            self.run_command(format_command("transport.play", mode), toast=False)

    def stop_playback(self) -> None:
        self.is_playing = False
        if self.audio is not None:
            self.audio.advancing = False
            self.audio.seek(0)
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

        if self.view_mode == "editor":
            px, py, pw, ph = self._pr_rect
            grid_x = px + KEY_RAIL_W
            grid_w = max(40.0, pw - KEY_RAIL_W)
            hx = grid_x + (beat - self.pr_left_beat) * self.pr_px_per_beat
            if grid_x <= hx <= grid_x + grid_w:
                ov.rounded_rect(
                    hx - 1.5,
                    py + PR_HEADER_H,
                    3.0,
                    self._pr_grid_h(),
                    fill=self.gesso.Color.from_hex(0x22D3EE),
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

        # 1. Persistent Topbar animated rendering pill (visible in BOTH Canvas & Editor!)
        pill_x = 816.0
        pill_w = max(140.0, min(260.0, vw - pill_x - 188.0))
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
        desc = self._render_job_desc[:14]
        ov.text(
            pill_x + 8.0, 16.0,
            f"RENDERING {elapsed:.1f}s · {desc}",
            font_size=10.0, mono=True, bold=True, color=C.from_hex(0xE9D5FF),
        )

        # 2. Editor Take Bar sweeping progress bar so focus stays right near Piano Roll
        if self.view_mode == "editor":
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
            self._execute_render_job(job, push=True)

    def _execute_render_job(self, job: dict[str, Any], *, push: bool) -> None:
        try:
            res = self.controller.command_render(job)
            self._hook_rendered(res)
            node_d = res["node"]
            hit = " (anchored)" if res.get("cache_hit") else ""
            self._last_render_error = None
            if push:
                self.notebook.push_toast(f"Ready: {node_d.get('label') or node_d['id']}{hit}")
                self.notebook.push_update()
            else:
                self.notebook.ctx.toast(f"Ready: {node_d.get('label') or node_d['id']}{hit}")
        except Exception as exc:
            msg = f"Render failed: {exc}"
            self.render_status = f"Error: {str(exc)[:48]}"
            self._last_render_error = msg
            if push:
                self.notebook.push_toast(msg)
                self.notebook.push_update()
            else:
                self.notebook.ctx.toast(msg)
        finally:
            self.render_busy = False
            self._sync_shell_policy()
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
        return max(40.0, ph - PR_HEADER_H - PR_HSCROLL_H)

    def _pr_total_beats(self) -> float:
        phrase = self._active_phrase()
        length_bars = float(phrase.payload.get("length_bars", 4.0)) if phrase else 4.0
        total = max(4.0, length_bars * 4.0)
        if phrase is not None:
            for nt in phrase.payload.get("notes") or []:
                end_b = float(nt.get("start_beat", 0.0)) + _note_dur(nt)
                if end_b > total:
                    total = math.ceil(end_b / 4.0) * 4.0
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

    def _snap(self, beat: float) -> float:
        s = max(0.0625, self.snap_beats)
        return max(0.0, round(beat / s) * s)

    def _hit_test_note(
        self, notes: list[dict[str, Any]], lx: float, ly: float
    ) -> tuple[int, str] | None:
        row_h = max(12.0, self._pr_grid_h() / VISIBLE_PITCH_ROWS)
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
            elif val == "editor":
                focal = self._focal_node() or self._active_phrase()
                if focal is not None:
                    self.run_command(format_command("view.focus", focal.id, open_editor=True), ctx=ctx, toast=False)

        @nb.on_click("btn_toggle_outliner")
        def _on_toggle_outliner(ctx: Any) -> None:
            self.run_command("view.toggle_outliner", ctx=ctx, toast=False)

        @nb.on_click("btn_outliner_hidden")
        def _on_outliner_hidden(ctx: Any) -> None:
            self.run_command("view.toggle_hidden", ctx=ctx, toast=False)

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

        @nb.on_click("btn_play")
        def _on_btn_play(_ctx: Any) -> None:
            self.toggle_playback(mode="melody")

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
            try:
                self.run_command(format_command("view.snap", float(ctx.value("snap_sel"))), ctx=ctx, toast=False)
            except ValueError:
                pass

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
            self.enqueue_render(engine_id="guide_synth", async_mode=False)

        @nb.on_click("btn_render_voice")
        def _on_render_voice(_ctx: Any) -> None:
            self.enqueue_render(engine_id=None, async_mode=True)

        @nb.on_change("lyrics_area")
        def _on_lyrics_change(ctx: Any, ev: dict[str, Any]) -> None:
            phrase = self._active_phrase()
            if phrase is not None:
                self.run_command(format_command("lyrics.set", phrase.id, str(ev.get("value", ""))), ctx=ctx, toast=False)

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

        @nb.on_event("file_drop")
        def _on_file_drop(ctx: Any, ev: dict[str, Any]) -> None:
            paths = ev.get("paths") or []
            if not paths:
                return
            first_path = str(paths[0])
            focal = self._focal_node()
            target_voice = focal if (focal is not None and focal.kind == "voice") else self._active_voice()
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
            self.run_command("graph.refresh_stale active_only=true", ctx=ctx)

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
                self.run_command(format_command("node.recompute", nid), ctx=ctx)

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

        # Register up to 10 universal NodeContextMenu action button handlers
        for _i in range(10):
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
            clicks = int(ev.get("clicks", 1))

            # Clicking backdrop closes open context menu cleanly
            if rid == "ctx_backdrop":
                self._context_menu = None
                return

            # Universal right-click on ANY node surface (`node:<id>`, `crumb:<id>`, `card:<id>`)
            if rid.startswith("node:"):
                target_id = rid[len("node:") :]
                if btn == "right" and target_id in self.controller.graph:
                    self.open_context_menu(target_id, sx, sy)
                return

            # Left DAG Outliner row clicks (`outliner:<node_id>`)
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

            if rid != "piano_roll":
                self._context_menu = None
                return

            self._context_menu = None
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            lx, ly = float(loc[0]), float(loc[1])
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
                    self.selected_note_index = None
                    self.run_command(format_command("note.delete", phrase.id, idx=hit[0]), ctx=ctx, toast=False)
                elif hit is None:
                    # Right-click empty piano roll opens Phrase NodeContextMenu!
                    self.open_context_menu(phrase.id, sx, sy)
                return

            if btn != "left":
                return

            if hit is not None:
                idx, mode = hit
                self.selected_note_index = idx
                nt = notes[idx]
                beat, pitch = self._local_to_beat_pitch(lx, ly)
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

            # Empty grid click: add note through CommandBus
            if not phrase.is_editable:
                ctx.toast("Phrase is derived/immutable — right-click or click Thaw to edit")
                return
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            snapped_beat = self._snap(beat)
            dur = max(self.snap_beats, 0.5)
            res = self.run_command(
                format_command("note.add", phrase.id, beat=snapped_beat, dur=dur, pitch=pitch, vel=96),
                ctx=ctx,
                toast=False,
            )
            if not res.ok:
                return
            new_idx = int(res.data.get("index", len(notes)))
            self.selected_note_index = new_idx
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
            if self._pr_hscroll_drag and ev.get("dragging"):
                loc = ev.get("local")
                if isinstance(loc, list) and len(loc) >= 1:
                    self._hscroll_from_local_x(float(loc[0]))
                return
            if not ev.get("dragging") or ev.get("region_id") != "piano_roll" or not self._pr_drag:
                return
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable:
                return
            idx = int(self._pr_drag["note_index"])
            lx, ly = float(loc[0]), float(loc[1])
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            mode = str(self._pr_drag["mode"])
            if mode == "resize":
                raw_end = max(self._pr_drag["orig_start"] + self.snap_beats, beat)
                new_dur = max(self.snap_beats, self._snap(raw_end - self._pr_drag["orig_start"]))
                if abs(new_dur - float(self._pr_drag["last_dur"])) > 1e-6:
                    self._pr_drag["last_dur"] = new_dur
                    self.run_command(format_command("note.resize", phrase.id, idx=idx, dur=new_dur), ctx=ctx, toast=False)
            else:
                delta_b = beat - float(self._pr_drag["start_beat"])
                new_start = self._snap(max(0.0, float(self._pr_drag["orig_start"]) + delta_b))
                if abs(new_start - float(self._pr_drag["last_start"])) > 1e-6 or pitch != int(self._pr_drag["last_pitch"]):
                    self._pr_drag["last_start"] = new_start
                    prev_pitch = int(self._pr_drag["last_pitch"])
                    self._pr_drag["last_pitch"] = pitch
                    self.run_command(
                        format_command("note.move", phrase.id, idx=idx, beat=new_start, pitch=pitch),
                        ctx=ctx,
                        toast=False,
                    )
                    if pitch != prev_pitch and self.audio is not None:
                        self.audio.audition_note(pitch, velocity=0.8, duration_sec=0.22)

        @nb.on_event("pointer_up")
        def _on_pointer_up(_ctx: Any, _ev: dict[str, Any]) -> None:
            self._pr_drag = None
            self._pr_hscroll_drag = False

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
                elif self.show_transcript:
                    self.show_transcript = False
                elif self.view_mode == "editor":
                    self.run_command("view.canvas", ctx=ctx, toast=False)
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
                mode = "realization" if (focal is not None and focal.kind == "realization") else "melody"
                self.toggle_playback(mode=mode)
                return

            if key in ("Delete", "Backspace") and self.view_mode == "editor":
                focal = self._focal_node()
                if focal is not None and focal.kind == "phrase" and focal.is_editable and self.selected_note_index is not None:
                    notes = focal.payload.get("notes") or []
                    if 0 <= self.selected_note_index < len(notes):
                        idx = self.selected_note_index
                        self.selected_note_index = None
                        self.run_command(format_command("note.delete", focal.id, idx=idx), ctx=ctx)

        @nb.render
        def _render(ctx: Any) -> Any:
            return self._render_studio(ctx)

    # --- Widget Registration Helper (respects floating NodeContextMenu occlusion) ---

    def _widget_occluded(self, rect: tuple[float, float, float, float]) -> bool:
        if self._context_menu is None:
            return False
        mrect = self._context_menu["rect"]
        return _rects_intersect(rect, mrect)

    # --- Rendering (Topbar + Canvas Home / Focused Editor + Command Bar + NodeContextMenu) ---

    def _render_studio(self, ctx: Any) -> Any:
        self._ensure_selections()
        vw, vh = self._logical_viewport(ctx)
        nb = self.notebook
        nb.clear_widgets()
        sc = ctx.screen
        C = self.gesso.Color

        # 1. Persistent Topbar
        sc.rounded_rect(
            6, 4, vw - 12, 42, corner_radius=8,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1F2937),
        )
        sc.text(16, 15, "SUPER STUDIO", font_size=13.5, bold=True, color=C.from_hex(0x38BDF8))
        sc.text(130, 17, self.status_message[:14], font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))

        dag_btn_rect = (182.0, 11.0, 58.0, 28.0)
        if not self._widget_occluded(dag_btn_rect):
            nb.button(
                "btn_toggle_outliner",
                "☰ DAG",
                accent=C.from_hex(0x0284C7 if self.show_outliner else 0x475569),
                rect=dag_btn_rect,
            )

        focal = self._focal_node()
        ed_kind_lbl = {
            "phrase": "♪ Phrase",
            "voice": "◈ Voice",
            "realization": "◉ Take",
            "decimal": "ƒ Value",
            "text": "¶ Text",
            "track": "▤ Track",
            "mix_board": "⊞ Mixer",
        }.get(focal.kind if focal else "", "♪ Editor")
        mode_rect = (246.0, 9.0, 188.0, 32.0)
        if not self._widget_occluded(mode_rect):
            nb.segmented_tabs(
                "mode_tabs",
                [("editor", ed_kind_lbl), ("canvas", "☍ Lineage")],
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
        if not self._widget_occluded(bpm_input_rect):
            nb.text_input(
                "bpm_input",
                "",
                value=f"{self._get_bpm():.0f}",
                placeholder="120",
                rect=bpm_input_rect,
            )
        if bpm_node is not None and self._context_menu is None:
            sc.hit_region(f"node:{bpm_node.id}", *bpm_box, capture_drag=False, cursor="pointer")

        # #key chip (right-clickable -> NodeContextMenu!)
        key_node = self._key_node()
        key_derived = key_node is not None and key_node.is_derived
        key_box = (576.0, 9.0, 134.0, 32.0)
        sc.rounded_rect(
            *key_box, corner_radius=5,
            fill=C.from_hex(0x131B2E if key_derived else 0x0F172A),
            border_width=1.1,
            border_color=C.from_hex(0x818CF8 if key_derived else 0x334155),
        )
        prefix_k = "ƒ#key" if key_derived else "#key"
        sc.text(
            584, 18,
            f"{prefix_k} {self._get_key()[:10]}",
            font_size=10.5, mono=True,
            color=C.from_hex(0xC7D2FE if key_derived else 0xE2E8F0),
        )
        if key_node is not None and self._context_menu is None:
            sc.hit_region(f"node:{key_node.id}", *key_box, capture_drag=False, cursor="pointer")

        play_rect = (720.0, 11.0, 86.0, 28.0)
        if not self._widget_occluded(play_rect):
            nb.button(
                "btn_play",
                "■ Stop" if self.is_playing else "▶ Play",
                accent=C.from_hex(0xEF4444 if self.is_playing else 0x22C55E),
                rect=play_rect,
            )

        undo_rect = (vw - 176.0, 11.0, 78.0, 28.0)
        redo_rect = (vw - 92.0, 11.0, 78.0, 28.0)
        if not self._widget_occluded(undo_rect):
            nb.button("btn_undo", "↶ Undo", accent=C.from_hex(0x64748B), rect=undo_rect)
        if not self._widget_occluded(redo_rect):
            nb.button("btn_redo", "↷ Redo", accent=C.from_hex(0x64748B), rect=redo_rect)

        ws = None
        if self.view_mode == "canvas":
            ws = self._render_canvas_home(ctx, vw, vh)
        else:
            ctx.patch_overlay("canvas_selection", [], space="world")
            self._render_focused_editor(ctx, vw, vh)

        # 2. Persistent Bottom Command Bar + Optional Transcript Drawer (`SPEC-015` §4.3)
        self._render_command_bar(ctx, vw, vh)

        # 3. Universal Floating NodeContextMenu (rendered last so it sits cleanly on top)
        if self._context_menu is not None:
            self._render_context_menu(ctx, vw, vh)

        return ws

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
        if not self._widget_occluded(cmd_rect):
            nb.text_input(
                "cmd_bar",
                "",
                value=self._cmd_input,
                placeholder="Type command (e.g. bpm 128 · phrase.transpose phrase_piano semitones=-12 · undo) + Enter",
                rect=cmd_rect,
            )
        if not self._widget_occluded(run_rect):
            nb.button("btn_cmd_run", "Run", accent=C.from_hex(0x0284C7), rect=run_rect)
        if not self._widget_occluded(log_rect):
            lbl = "Hide Log" if self.show_transcript else f"Log ({len(self.bus.transcript)})"
            nb.button("btn_toggle_log", lbl, accent=C.from_hex(0x475569), rect=log_rect)

    def _render_context_menu(self, ctx: Any, vw: float, vh: float) -> None:
        menu = self._context_menu
        if not menu:
            return
        nid = str(menu["node_id"])
        if nid not in self.controller.graph:
            self._context_menu = None
            return
        node = self.controller.graph.get(nid)
        items: list[tuple[str, str, int]] = menu["items"]
        mx, my, mw, mh = menu["rect"]
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color

        # Backdrop catch-all hit_region closes menu when clicking outside
        sc.hit_region("ctx_backdrop", 0.0, 0.0, vw, vh, capture_drag=False)

        # Menu container
        sc.rounded_rect(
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
        sc.text(mx + 12, my + 8, _display_name(node)[:24], font_size=12.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.rounded_rect(mx + mw - 76, my + 7, 66, 18, corner_radius=4, fill=C.from_hex(status_col))
        sc.text(mx + mw - 70, my + 10, status_tag, font_size=9.5, mono=True, bold=True, color=C.from_hex(0x0B1020))

        tags = self.controller.graph.tags_for_node(nid)
        tag_str = f" · #{', #'.join(tags)}" if tags else ""
        sc.text(
            mx + 12, my + 28,
            f"{node.kind} · {nid}{tag_str}"[:42],
            font_size=10.0, mono=True, color=C.from_hex(0x94A3B8),
        )
        sc.rounded_rect(mx + 8, my + 44, mw - 16, 1.0, fill=C.from_hex(0x1E293B))

        # Inline Name input + Save button (name/share or rename any node in place!)
        nb.text_input(
            "ctx_rename_input",
            "",
            value=self._ctx_rename_val,
            placeholder="Name to share...",
            rect=(mx + 8.0, my + 50.0, mw - 80.0, 26.0),
        )
        nb.button(
            "btn_ctx_rename_save",
            "Save",
            accent=C.from_hex(0x0284C7),
            rect=(mx + mw - 66.0, my + 50.0, 58.0, 26.0),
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
            )
            nb.button(
                "btn_ctx_replace_apply",
                "⇄ Use",
                accent=C.from_hex(0x38BDF8),
                rect=(mx + mw - 72.0, my + 82.0, 64.0, 26.0),
            )

        actions_y = float(menu.get("actions_y", 86.0))
        sc.rounded_rect(mx + 8, my + actions_y - 4.0, mw - 16, 1.0, fill=C.from_hex(0x1E293B))

        iy = my + actions_y
        for idx, (label, cmd_line, accent_hex) in enumerate(items[:10]):
            verb_hint = cmd_line.split(" ")[0]
            btn_text = f"{label}   [{verb_hint}]"
            nb.button(
                f"ctx_item_{idx}",
                btn_text,
                accent=C.from_hex(accent_hex),
                rect=(mx + 8.0, iy, mw - 16.0, 27.0),
            )
            iy += 32.0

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
        if not self._widget_occluded(back_rect):
            nb.button("btn_back_canvas", "☍ Lineage", accent=C.from_hex(0x334155), rect=back_rect)

        cx = 104.0
        # Revolver chambers: each kind remembers its own chambered node; left-click rotates, right-click opens menu!
        chambers: list[tuple[str, str]] = [
            ("phrase", "♪ Phrase"),
            ("voice", "◈ Voice"),
            ("realization", "◉ Take"),
            ("track", "▤ Track"),
            ("mix_board", "⊞ Mixer"),
        ]
        focal_kind = focal.kind if focal is not None else ""
        for kind, lbl in chambers:
            has_any = bool(g.nodes(kind=kind))
            chamber_node = self._chamber_node(kind)
            is_active = focal_kind == kind
            cw = 88.0 if kind in ("phrase", "voice") else 76.0
            fill_hex = 0x0284C7 if is_active else (0x111827 if has_any else 0x0A101D)
            bdr_hex = 0x38BDF8 if is_active else (0x334155 if has_any else 0x1E293B)
            txt_hex = 0xF8FAFC if is_active else (0xCBD5E1 if has_any else 0x475569)
            sc.rounded_rect(
                cx, 53, cw, 24, corner_radius=5,
                fill=C.from_hex(fill_hex), border_width=1.2 if is_active else 1.0, border_color=C.from_hex(bdr_hex),
            )
            sc.text(cx + 8, 59, lbl, font_size=10.5, mono=True, bold=is_active, color=C.from_hex(txt_hex))
            if self._context_menu is None and (has_any or chamber_node is not None):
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
            raw_lbl = f"{'ƒ ' if node.is_derived else ''}{_display_name(node)}"
            lbl = (raw_lbl[:17] + "…") if len(raw_lbl) > 18 else raw_lbl
            cw = max(68.0, min(168.0, len(lbl) * 6.8 + 18.0))
            if cx + cw > vw - 18.0:
                return
            fill_hex = 0x1E3A5F if active else (0x1F1A12 if node.is_derived else 0x111827)
            bdr_hex = 0x38BDF8 if active else (0xF59E0B if node.is_derived else 0x334155)
            sc.rounded_rect(
                cx, 53, cw, 24, corner_radius=5,
                fill=C.from_hex(fill_hex), border_width=1.2 if active else 1.0, border_color=C.from_hex(bdr_hex),
            )
            sc.text(
                cx + 7, 59, lbl,
                font_size=10.0, mono=True, bold=active,
                color=C.from_hex(0xF8FAFC if active else 0xCBD5E1),
            )
            if self._context_menu is None:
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

    def _render_outliner_rail(self, ctx: Any, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        state = self.controller.get_state()

        ox, oy, ow, oh = 12.0, 84.0, OUTLINER_W, max(240.0, vh - 128.0)
        sc.rounded_rect(
            ox, oy, ow, oh, corner_radius=8,
            fill=C.from_hex(0x0D1526), border_width=1.1, border_color=C.from_hex(0x1E293B),
        )
        sc.text(ox + 9, oy + 9, "DAG", font_size=11.5, bold=True, color=C.from_hex(0x38BDF8))

        # Compact hygiene actions right in the Outliner header
        stale_n = len(state["active_stale_nodes"])
        unused_n = len(state["unused_takes"])
        for wid, lbl, acc, rect in [
            ("btn_refresh_stale", f"↻{stale_n}", 0xA855F7 if stale_n else 0x475569, (ox + 72.0, oy + 5.0, 36.0, 22.0)),
            ("btn_prune_unused", f"×{unused_n}", 0x64748B, (ox + 112.0, oy + 5.0, 34.0, 22.0)),
            ("btn_outliner_hidden", "Hid", 0x0284C7 if self.show_hidden_nodes else 0x334155, (ox + 150.0, oy + 5.0, 36.0, 22.0)),
        ]:
            if not self._widget_occluded(rect):
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        sc.rounded_rect(ox + 8, oy + 31, ow - 16, 1.0, fill=C.from_hex(0x1E293B))

        # Build grouped items (flat virtualized list for smooth scrolling)
        groups: list[tuple[str, list[Node]]] = [
            ("PHRASES", list(g.nodes(kind="phrase"))),
            ("VOICES", list(g.nodes(kind="voice"))),
            ("TAKES", list(g.nodes(kind="realization"))),
            ("TRACKS", list(g.nodes(kind="track"))),
            ("MIXERS", [*g.nodes(kind="mix_board"), *g.nodes(kind="mix_channel"), *g.nodes(kind="fx_chain")]),
            ("VALUES", [
                n for n in (*g.nodes(kind="decimal"), *g.nodes(kind="text"), *g.nodes(kind="curve"))
                if self.show_hidden_nodes or n.is_named or g.tags_for_node(n.id)
            ]),
        ]
        flat_rows: list[tuple[str, Node | None]] = []
        for title, items in groups:
            vis_items = [
                n for n in items
                if self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "voice", "realization", "track", "mix_board") or g.tags_for_node(n.id)
            ]
            if not vis_items:
                continue
            flat_rows.append((f"{title} ({len(vis_items)})", None))
            for n in vis_items:
                flat_rows.append(("", n))

        list_y = oy + 36.0
        list_h = max(60.0, oh - 42.0)
        row_h = 24.0
        max_vis = max(1, int(list_h // row_h))
        max_scroll = max(0, len(flat_rows) - max_vis)
        self._outliner_scroll = max(0, min(self._outliner_scroll, max_scroll))

        if self._context_menu is None:
            sc.hit_region("outliner_scroll", ox, list_y, ow, list_h, capture_drag=False, capture_wheel=True)

        sb_w = 6.0 if max_scroll > 0 else 0.0
        row_w = ow - 12.0 - sb_w

        sc.push_clip(ox + 2, list_y, ow - 4 - sb_w, list_h)
        ry = list_y
        for heading, node in flat_rows[self._outliner_scroll : self._outliner_scroll + max_vis + 1]:
            if ry + 14.0 > list_y + list_h:
                break
            if node is None:
                sc.text(ox + 9, ry + 5, heading, font_size=9.5, mono=True, bold=True, color=C.from_hex(0x64748B))
            else:
                is_focal = node.id == self.focal_node_id
                is_chamber = self.selection_by_kind.get(node.kind) == node.id
                stale = g.is_stale(node.id)
                fill_hex = 0x1E3A5F if is_focal else (0x131D31 if is_chamber else 0x0B1220)
                bdr_hex = 0x38BDF8 if is_focal else (0x334155 if is_chamber else 0x162033)
                sc.rounded_rect(
                    ox + 6, ry + 1, row_w, row_h - 3, corner_radius=4,
                    fill=C.from_hex(fill_hex), border_width=1.0 if (is_focal or is_chamber) else 0.5,
                    border_color=C.from_hex(bdr_hex),
                )
                prefix = "!" if stale else ("ƒ" if node.is_derived else ("▸" if is_focal else ("·" if is_chamber else " ")))
                pre_col = 0xEF4444 if stale else (0xFBBF24 if node.is_derived else (0x38BDF8 if is_focal else 0x64748B))
                sc.text(ox + 10, ry + 5, prefix, font_size=10.0, mono=True, bold=True, color=C.from_hex(pre_col))
                raw_n = _display_name(node)
                shown = (raw_n[:17] + "…") if len(raw_n) > 18 else raw_n
                sc.text(
                    ox + 22, ry + 5, shown,
                    font_size=10.0, mono=True, bold=is_focal,
                    color=C.from_hex(0xF8FAFC if is_focal else 0xCBD5E1),
                )
                if self._context_menu is None:
                    sc.hit_region(f"outliner:{node.id}", ox + 6, ry + 1, row_w, row_h - 3, capture_drag=False, cursor="pointer")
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
        elif focal.kind == "voice":
            self._render_voice_editor(ctx, vw, vh, focal)
        elif focal.kind == "realization":
            self._render_realization_editor(ctx, vw, vh, focal)
        elif focal.kind in ("decimal", "text"):
            self._render_value_editor(ctx, vw, vh, focal)
        else:
            self._render_generic_node_editor(ctx, vw, vh, focal)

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
        if not self._widget_occluded(v_sel_r):
            nb.dropdown("voice_ed_sel", "Voice", v_opts, value=voice.id, rect=v_sel_r)
        if self._context_menu is None:
            sc.hit_region(f"node:{voice.id}", *v_sel_r, capture_drag=False)

        v_ren_r = (cx + 210.0, 87.0, 146.0, 28.0)
        if not self._widget_occluded(v_ren_r):
            nb.text_input("voice_ed_rename", "", value=_display_name(voice), placeholder="Rename voice...", rect=v_ren_r)

        new_v_r = (cx + 362.0, 87.0, 76.0, 28.0)
        if not self._widget_occluded(new_v_r):
            nb.button("btn_new_voice", "+ Voice", accent=C.from_hex(0x38BDF8), rect=new_v_r)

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
        if not self._widget_occluded(seed_r):
            nb.text_input("seed_input", "", value=str(self.seed_value), rect=seed_r)
        if self._context_menu is None:
            sc.hit_region(f"node:{seed_node.id}", *seed_box, capture_drag=False, cursor="pointer")

        for wid, lbl, acc, rect in [
            ("btn_roll_seed", "Rnd", 0x64748B, (vw - 212.0, 87.0, 38.0, 28.0)),
            ("btn_preview_guide", "⚡ Guide", 0x22C55E, (vw - 168.0, 87.0, 74.0, 28.0)),
            (
                "btn_render_voice",
                "◌ Busy..." if self.render_busy else "✦ Render",
                0xF59E0B if self.render_busy else 0xA855F7,
                (vw - 88.0, 87.0, 76.0, 28.0),
            ),
        ]:
            if not self._widget_occluded(rect):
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

        role = str(voice.payload.get("role", "vocal"))
        eng = str(voice.payload.get("engine_id", "acestep"))
        model_ref = str(voice.payload.get("model_ref", ""))
        dp = dict(voice.payload.get("default_params") or {})
        ref_path = str(voice.payload.get("reference_audio_path") or "")
        if self._voice_ref_node_id != voice.id:
            self._voice_ref_node_id = voice.id
            self._voice_ref_buf = ref_path

        # 1. Engine FIRST (drives Model/Instrument choices and auto-forces Role when obvious)
        sc.text(lx + 14, ly + 46, "Engine", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
        eng_r = (lx + 110.0, ly + 40.0, min(296.0, lw - 126.0), 28.0)
        if not self._widget_occluded(eng_r):
            nb.dropdown(
                "voice_engine_sel",
                "",
                [
                    ("finnish_svs", "Finnish SVS 2.0 (78.9M)"),
                    ("stem_synth", "Stem Synth v1 (58.5M)"),
                    ("acestep", "ACE-Step 1.5 Dual-LoRA"),
                    ("guide_synth", "Guide Synth (Instant)"),
                ],
                value=eng,
                rect=eng_r,
            )

        # 2. Instrument (for Stem Synth) or Model (for SVS / ACE-Step / Guide)
        if eng == "stem_synth":
            sc.text(lx + 14, ly + 86, "Instrument", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            cur_inst = resolve_stem_instrument(
                str(dp.get("instrument", "")).strip()
                or (model_ref if model_ref != DEFAULT_STEM_MODEL_REF else "")
                or "piano"
            )
            inst_opts = [(ic, ic.replace("_", " ").title()) for ic in STEM_INSTRUMENTS]
            inst_r = (lx + 110.0, ly + 80.0, min(220.0, lw - 210.0), 28.0)
            if not self._widget_occluded(inst_r):
                nb.dropdown("voice_stem_inst_sel", "", inst_opts, value=cur_inst, rect=inst_r)
            sc.text(
                inst_r[0] + inst_r[2] + 10.0, ly + 88,
                f"{DEFAULT_STEM_MODEL_REF}.pt",
                font_size=10.0, mono=True, color=C.from_hex(0x64748B),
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
            if not self._widget_occluded(mod_r):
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
            if not self._widget_occluded(role_r):
                nb.segmented_tabs("voice_role_tabs", [("vocal", "Vocal"), ("instrument", "Instrument")], value=role, rect=role_r)

        # Reference Audio Drop Zone (`file_drop` enabled!)
        ref_y = ly + 168.0
        sc.rounded_rect(
            lx + 14, ref_y, lw - 28, 114.0, corner_radius=7,
            fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x38BDF8 if ref_path else 0x334155),
        )
        sc.text(lx + 24, ref_y + 10, "Zero-Shot Timbre Reference Audio (Drop .WAV / .FLAC anywhere)", font_size=11.0, bold=True, color=C.from_hex(0x38BDF8))
        ref_in_r = (lx + 24.0, ref_y + 36.0, lw - 122.0, 28.0)
        if not self._widget_occluded(ref_in_r):
            nb.text_input("voice_ref_input", "", value=self._voice_ref_buf, placeholder="/path/to/singer_or_instrument.wav", rect=ref_in_r)
        ref_btn_r = (lx + lw - 92.0, ref_y + 36.0, 68.0, 28.0)
        if not self._widget_occluded(ref_btn_r):
            nb.button("btn_voice_ref_apply", "Apply", accent=C.from_hex(0x0284C7), rect=ref_btn_r)
        sc.text(
            lx + 24, ref_y + 76,
            f"Active ref: {Path(ref_path).name}" if ref_path else "Active ref: (none — using default model timbre)",
            font_size=10.5, mono=True, color=C.from_hex(0x22C55E if ref_path else 0x64748B),
        )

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
                f"◆ Anchored: {rn_lbl} ({dur_s:.1f}s)",
                font_size=10.5, mono=True, color=C.from_hex(0x38BDF8),
            )
            pt_r = (lx + lw - 208.0, tp_y + 32.0, 92.0, 28.0)
            if not self._widget_occluded(pt_r):
                nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x22C55E), rect=pt_r)
        else:
            sc.text(
                lx + 24, tp_y + 36,
                f"No clip yet for seed={self.seed_value} — click ⚡ Guide or ✦ Render",
                font_size=10.5, mono=True, color=C.from_hex(0x94A3B8),
            )
        ep_r = (lx + lw - 110.0, tp_y + 32.0, 86.0, 28.0)
        if not self._widget_occluded(ep_r):
            nb.button("btn_voice_edit_phrase", "♪ Phrase", accent=C.from_hex(0x475569), rect=ep_r)

        # Right Panel: Live Caption Editor (bound to upstream `caption_node_id`!)
        rx = lx + lw + 12.0
        rw = max(260.0, vw - rx - 12.0)
        sc.rounded_rect(
            rx, ly, rw, lh, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        cap_nid = voice.payload.get("caption_node_id")
        cap_target = str(cap_nid) if (cap_nid and str(cap_nid) in self.controller.graph) else voice.id
        sc.text(rx + 14, ly + 12, "Timbre / Performance Caption", font_size=12.5, bold=True, color=C.from_hex(0xF8FAFC))
        # BUG-022 fix: cover BOTH header AND caption TextArea so right-click works anywhere inside the box!
        if self._context_menu is None:
            sc.hit_region(f"node:{cap_target}", rx, ly, rw, lh, capture_drag=False)
        sc.text(
            rx + 14, ly + 32,
            f"Node: {cap_nid} (right-click header for DAG menu)" if cap_nid else "Inline voice caption",
            font_size=10.0, mono=True, color=C.from_hex(0x64748B),
        )
        cap_r = (rx + 12.0, ly + 52.0, rw - 24.0, max(160.0, lh - 120.0))
        if not self._widget_occluded(cap_r):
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
        stale = g.is_stale(real.id)
        dur_s = float(real.payload.get("duration_sec", 0.0))
        sr = int(real.payload.get("sample_rate", 48000))
        eng = str(real.payload.get("metrics", {}).get("engine_id") or "?")
        model = str(real.payload.get("metrics", {}).get("model_ref") or "—")
        sc.text(px + 18, py + 16, f"Take Inspector · {_display_name(real)}", font_size=15.0, bold=True, color=C.from_hex(0xF8FAFC))
        sc.text(
            px + 18, py + 44,
            f"ID: {real.id} · Engine: {eng} ({model}) · {dur_s:.2f}s @ {sr} Hz · {'STALE' if stale else 'FRESH'}",
            font_size=11.5, mono=True, color=C.from_hex(0xF59E0B if stale else 0x22C55E),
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
            if not self._widget_occluded(r):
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
                    if self._context_menu is None:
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
            if not self._widget_occluded(in_r):
                if node.kind == "decimal":
                    nb.text_input("val_editor_input", "", value=self._val_edit_buf, placeholder="Value...", rect=in_r)
                else:
                    nb.text_area("val_editor_input", "", value=self._val_edit_buf, placeholder="Text value...", rect=in_r)
            if self._context_menu is None:
                sc.hit_region(f"node:{node.id}", *in_r, capture_drag=False)
            ap_r = (px + min(420.0, pw - 130.0) + 28.0, y, 86.0, 28.0)
            if not self._widget_occluded(ap_r):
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
                if not self._widget_occluded(r):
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
                if not self._widget_occluded(r):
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
                if self._context_menu is None:
                    sc.hit_region(f"crumb:{rn.id}", *rr, capture_drag=False, cursor="pointer")
                y += 34.0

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
        if not self._widget_occluded(menu_r):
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
                if self._context_menu is None:
                    sc.hit_region(f"crumb:{un.id}", *rr, capture_drag=False, cursor="pointer")
                y += 34.0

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
        p_w = 160.0 if compact else 200.0
        ren_w = 104.0 if compact else 128.0
        new_w = 64.0 if compact else 76.0
        key_w = 66.0 if compact else 84.0
        p_sel_rect = (cx + 6.0, 87.0, p_w, 28.0)
        if not self._widget_occluded(p_sel_rect):
            nb.dropdown("phrase_sel", "Phrase", phrase_opts, value=phrase.id if phrase else "", rect=p_sel_rect)
        if phrase is not None and self._context_menu is None:
            sc.hit_region(f"node:{phrase.id}", *p_sel_rect, capture_drag=False)

        p_ren_rect = (p_sel_rect[0] + p_w + 5.0, 87.0, ren_w, 28.0)
        if not self._widget_occluded(p_ren_rect):
            nb.text_input(
                "phrase_rename", "",
                value=_display_name(phrase) if phrase else "",
                placeholder="Rename...", rect=p_ren_rect,
            )
        new_x = p_ren_rect[0] + ren_w + 5.0
        key_x = new_x + new_w + 5.0
        for wid, lbl, acc, rect in [
            ("btn_new_phrase", "+ Phrase" if not compact else "+ New", 0x38BDF8, (new_x, 87.0, new_w, 28.0)),
            ("btn_detect_key", "Key→#key" if not compact else "Key", 0x818CF8, (key_x, 87.0, key_w, 28.0)),
        ]:
            if not self._widget_occluded(rect):
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        if phrase is not None and not phrase.is_editable:
            thaw_r = (key_x + key_w + 5.0, 87.0, 68.0 if compact else 84.0, 28.0)
            if not self._widget_occluded(thaw_r):
                nb.button("btn_thaw_phrase", "Thaw" if compact else "Thaw Copy", accent=C.from_hex(0xF59E0B), rect=thaw_r)

        voice_opts = [
            (v.id, (_display_name(v)[:16] + "…") if len(_display_name(v)) > 17 else _display_name(v))
            for v in self._voices()
        ]
        v_w = 166.0 if compact else 196.0
        snap_w = 74.0 if compact else 86.0
        v_rect = (vw - 298.0 - snap_w - 6.0 - v_w, 87.0, v_w, 28.0)
        if not self._widget_occluded(v_rect):
            nb.dropdown("voice_sel", "Voice", voice_opts, value=voice.id if voice else "", rect=v_rect)
        if voice is not None and self._context_menu is None:
            sc.hit_region(f"node:{voice.id}", *v_rect, capture_drag=False)

        snap_r = (vw - 298.0 - snap_w, 87.0, snap_w, 28.0)
        if not self._widget_occluded(snap_r):
            nb.dropdown(
                "snap_sel", "Snap" if not compact else "",
                [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4"), ("2.0", "1/2")],
                value=f"{self.snap_beats}", rect=snap_r,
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
        if not self._widget_occluded(seed_r):
            nb.text_input("seed_input", "", value=str(self.seed_value), rect=seed_r)
        if self._context_menu is None:
            sc.hit_region(f"node:{seed_node.id}", *seed_box, capture_drag=False, cursor="pointer")
        for wid, lbl, acc, rect in [
            ("btn_roll_seed", "Rnd", 0x64748B, (vw - 212.0, 87.0, 38.0, 28.0)),
            ("btn_preview_guide", "⚡ Guide", 0x22C55E, (vw - 168.0, 87.0, 74.0, 28.0)),
            (
                "btn_render_voice",
                "◌ Busy..." if self.render_busy else "✦ Render",
                0xF59E0B if self.render_busy else 0xA855F7,
                (vw - 88.0, 87.0, 76.0, 28.0),
            ),
        ]:
            if not self._widget_occluded(rect):
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        # --- Piano Roll Card ---
        px, py, pw, ph = self._pr_geometry(vw, vh)
        sc.rounded_rect(
            px, py, pw, ph, corner_radius=8,
            fill=C.from_hex(0x0B1220), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.rounded_rect(px, py, pw, PR_HEADER_H, corner_radius=0, fill=C.from_hex(0x111827))
        length_bars = float(phrase.payload.get("length_bars", 4.0)) if phrase else 4.0
        total_beats = max(4.0, length_bars * 4.0)
        notes = list(phrase.payload.get("notes") or []) if phrase else []
        derived_mark = " · ƒ DERIVED (read-only)" if (phrase is not None and phrase.is_derived) else ""
        sc.text(
            px + 10, py + 7,
            f"Piano Roll ({midi_name(self.pr_top_pitch - VISIBLE_PITCH_ROWS + 1)}..{midi_name(self.pr_top_pitch)}) · {len(notes)} notes · {length_bars:.0f} bars{derived_mark}",
            font_size=11.5, bold=True, color=C.from_hex(0xFBBF24 if derived_mark else 0xE2E8F0),
        )

        # Explicit Piano Roll horizontal zoom `−` / `+` buttons (`SPEC-015` §4.4)
        sc.text(
            px + pw - 134, py + 8,
            f"{self.pr_px_per_beat:.0f}px",
            font_size=10.5, mono=True, color=C.from_hex(0x94A3B8),
        )
        z_out_r = (px + pw - 92.0, py + 3.0, 40.0, 22.0)
        z_in_r = (px + pw - 48.0, py + 3.0, 40.0, 22.0)
        if not self._widget_occluded(z_out_r):
            nb.button("btn_pr_zoom_out", "−", accent=C.from_hex(0x475569), rect=z_out_r)
        if not self._widget_occluded(z_in_r):
            nb.button("btn_pr_zoom_in", "+", accent=C.from_hex(0x475569), rect=z_in_r)

        # Clip inner grid + notes cleanly (reserving bottom `PR_HSCROLL_H` for horizontal scrollbar — `BUG-024`)
        total_beats = self._pr_total_beats()
        self._set_pr_left_beat(self.pr_left_beat)
        grid_h = self._pr_grid_h()
        row_h = max(12.0, grid_h / VISIBLE_PITCH_ROWS)
        in_scale = parse_scale_pcs(self._get_key())
        grid_x = px + KEY_RAIL_W
        grid_w = max(40.0, pw - KEY_RAIL_W)

        sc.push_clip(px + 1, py + PR_HEADER_H, pw - 2, grid_h)
        for r in range(VISIBLE_PITCH_ROWS):
            pitch = self.pr_top_pitch - r
            ry = py + PR_HEADER_H + r * row_h
            pc = pitch % 12
            is_black = pc in BLACK_PCS
            in_key = pc in in_scale
            sc.rounded_rect(
                px + 1, ry, KEY_RAIL_W - 2, row_h - 1,
                fill=C.from_hex(0x1E293B if is_black else 0x334155),
            )
            if pc == 0 or r % 3 == 0:
                sc.text(
                    px + 6, ry + max(1.0, (row_h - 10.0) * 0.4),
                    midi_name(pitch), font_size=10.0, mono=True,
                    color=C.from_hex(0x38BDF8 if pc == 0 else 0xCBD5E1),
                )
            row_col = (
                C.from_hex(0x132036)
                if in_key and not is_black
                else (C.from_hex(0x0E1728) if in_key else C.from_hex(0x090F1C))
            )
            sc.rounded_rect(grid_x, ry, grid_w, row_h - 1, fill=row_col)

        # Clip beat grid & notes strictly right of the keyboard rail so horizontal scrolling never overlaps keys
        sc.push_clip(grid_x, py + PR_HEADER_H, grid_w - 1, grid_h)
        b = float(max(0, int(math.floor(self.pr_left_beat))))
        while b <= total_beats + 0.01:
            bx = grid_x + (b - self.pr_left_beat) * self.pr_px_per_beat
            if bx > px + pw:
                break
            if bx >= grid_x - 2.0:
                is_bar = abs(b % 4.0) < 1e-6
                sc.rounded_rect(
                    bx, py + PR_HEADER_H, 1.5 if is_bar else 1.0, grid_h,
                    fill=C.from_hex(0x334155 if is_bar else 0x1E293B),
                )
                if is_bar:
                    sc.text(
                        bx + 3.0, py + PR_HEADER_H + 2.0,
                        f"B{int(b // 4) + 1}", font_size=9.0, mono=True, color=C.from_hex(0x64748B),
                    )
            b += 1.0

        for idx, nt in enumerate(notes):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            nx = grid_x + (float(nt.get("start_beat", 0.0)) - self.pr_left_beat) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx + nw < grid_x or nx > px + pw:
                continue
            ny = py + PR_HEADER_H + row * row_h + 1.0
            nh = max(6.0, row_h - 3.0)
            is_sel = self.selected_note_index == idx
            base_col = 0xD97706 if (phrase is not None and phrase.is_derived) else (0x0EA5E9 if is_sel else 0x0284C7)
            sc.rounded_rect(
                nx, ny, nw, nh, corner_radius=4.0,
                fill=C.from_hex(base_col),
                border_width=1.6 if is_sel else 1.0,
                border_color=C.from_hex(0xF8FAFC if is_sel else 0x7DD3FC),
            )
            if nw >= 28.0:
                sc.text(
                    nx + 4.0, ny + max(0.0, (nh - 10.0) * 0.35),
                    midi_name(pitch), font_size=10.0, mono=True, bold=True,
                    color=C.from_hex(0xF8FAFC),
                )
        sc.pop_clip()
        sc.pop_clip()

        # Interactive Bottom Horizontal Scrollbar (`BUG-024`)
        hs_y = py + PR_HEADER_H + grid_h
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

        if self._context_menu is None:
            sc.hit_region(
                "piano_roll", px, py + PR_HEADER_H, pw, grid_h,
                capture_drag=True, capture_wheel=True, cursor="crosshair",
            )
            sc.hit_region(
                "piano_roll_hscroll", grid_x, hs_y, grid_w, PR_HSCROLL_H,
                capture_drag=True, capture_wheel=True, cursor="pointer",
            )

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
            stale_txt = " · STALE" if self.controller.graph.is_stale(rn.id) else ""
            prefix = "◆ Anchored:" if self._anchor_hit else "Take:"
            sc.text(
                px + 12, bar_y + 9,
                f"{prefix} {_display_name(rn)} ({eng_id}, {dur_s:.1f}s){stale_txt} · {self.render_status}",
                font_size=11.0, mono=True, color=C.from_hex(0x38BDF8 if self._anchor_hit else 0xE2E8F0),
            )
            pt_r = (px + pw - 106.0, bar_y + 2.0, 96.0, 28.0)
            if not self._widget_occluded(pt_r):
                nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x38BDF8), rect=pt_r)
            if self._context_menu is None:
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
        lyrics_text = self._phrase_lyrics(phrase) if phrase else ""
        report = align_lyrics_to_notes(lyrics_text, notes)
        syls = syllabify_text(lyrics_text)
        ipa = text_to_ipa(lyrics_text)

        sc.text(rx + 12, py + 10, "Finnish Lyrics & Guard", font_size=12.0, bold=True)
        lyr_target_id = str(phrase.payload.get("lyrics_node_id") or (phrase.id if phrase else ""))
        ta_h = max(126.0, ph * 0.42)
        # BUG-022 fix: cover BOTH header AND the full Lyrics TextArea so right-click works anywhere inside the box!
        if lyr_target_id and lyr_target_id in self.controller.graph and self._context_menu is None:
            sc.hit_region(f"node:{lyr_target_id}", rx, py, rw, 36.0 + ta_h, capture_drag=False)

        is_overflow = "overflow" in report.status.lower()
        badge_col = (
            C.from_hex(0x16A34A)
            if report.status == "ok"
            else (C.from_hex(0xDC2626) if is_overflow else C.from_hex(0x475569))
        )
        badge_label = "OVERFLOW" if is_overflow else report.status.upper()
        sc.rounded_rect(rx + rw - 134, py + 7, 124, 22, corner_radius=5, fill=badge_col)
        sc.text(
            rx + rw - 126, py + 12,
            f"{report.syllable_count}/{report.note_count} {badge_label}",
            font_size=10.5, mono=True, bold=True, color=C.from_hex(0xF8FAFC),
        )

        ta_r = (rx + 10.0, py + 36.0, rw - 20.0, ta_h)
        if not self._widget_occluded(ta_r):
            nb.text_area(
                "lyrics_area", "",
                value=lyrics_text,
                placeholder="[Chorus]\nKirjoita suomenkieliset lyriikat...",
                rect=ta_r,
            )

        info_y = py + 44 + ta_h
        sc.text(
            rx + 12, info_y,
            f"Syllables ({len(syls)}): {' · '.join(syls[:14])}" if syls else "Syllables: —",
            font_size=11.0, mono=True, color=C.from_hex(0x38BDF8), max_width=rw - 24,
        )
        sc.text(
            rx + 12, info_y + 32,
            f"IPA: {ipa[:88]}" if ipa else "IPA: —",
            font_size=11.0, mono=True, color=C.from_hex(0xCBD5E1), max_width=rw - 24,
        )
        if report.warnings:
            sc.rounded_rect(
                rx + 10, info_y + 66, rw - 20, 32, corner_radius=5,
                fill=C(127, 29, 29, 210), border_width=1.0, border_color=C.from_hex(0xF87171),
            )
            warn_s = str(report.warnings[0])
            if len(warn_s) > 46:
                warn_s = warn_s[:45] + "…"
            sc.text(
                rx + 16, info_y + 75,
                warn_s,
                font_size=10.0, mono=True, color=C.from_hex(0xFECACA),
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
            if self._context_menu is None:
                sc.hit_region(f"node:{voice.id}", rx + 10, vy, rw - 20, 62.0, capture_drag=False)

    # --- Scoped Local Lineage View (with optional Full Graph toggle — `WRK-020`) ---

    def _render_canvas_home(self, ctx: Any, vw: float, vh: float) -> Any:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        state = self.controller.get_state()
        focal = self._focal_node()

        # Lineage Subbar
        sc.rounded_rect(
            12, 52, vw - 24, 36, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        for wid, lbl, acc, rect in [
            ("btn_back_editor", "← Back to Editor", 0x0284C7, (18.0, 56.0, 120.0, 28.0)),
            ("btn_refresh_stale", f"↻ Stale ({len(state['active_stale_nodes'])})", 0xA855F7, (144.0, 56.0, 108.0, 28.0)),
            ("btn_prune_unused", f"× Prune ({len(state['unused_takes'])})", 0x64748B, (258.0, 56.0, 102.0, 28.0)),
        ]:
            if not self._widget_occluded(rect):
                nb.button(wid, lbl, accent=C.from_hex(acc), rect=rect)

        all_r = (368.0, 56.0, 154.0, 28.0)
        if not self._widget_occluded(all_r):
            nb.toggle("chk_lineage_all", "Full Graph", value=self.lineage_show_all, rect=all_r)

        hid_r = (530.0, 56.0, 178.0, 28.0)
        if not self._widget_occluded(hid_r):
            nb.toggle(
                "chk_show_hidden",
                f"Hidden ({state['unnamed_count']})",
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
            nodes = [g.get(nid) for nid in g.topological_order(list(sub_ids)) if nid in g]
            scope_hint = f"Local Lineage of {_display_name(focal)} ({len(nodes)} connected nodes)"
        else:
            nodes = [
                n for n in g.nodes()
                if self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "voice", "realization", "track", "mix_board")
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
        for col in sorted(by_col.keys()):
            for idx_in_col, n in enumerate(by_col[col]):
                sub_col = idx_in_col // 3
                row = idx_in_col % 3
                x = col_x_start[col] + sub_col * 340.0
                y = row * 255.0
                stale = g.is_stale(n.id)
                is_sel = n.id == self.selected_entity_id
                status = "fault" if stale else ("frozen" if n.is_derived else "running")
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
                if stale:
                    ws.add_badge(cidx, "STALE")
                tags = g.tags_for_node(n.id)
                if tags:
                    ws.add_metric(cidx, "TAG", ",".join(tags), C.from_hex(0x38BDF8))
                if n.kind == "decimal":
                    ws.add_metric(cidx, "VAL", f"{n.payload.get('value')} {n.payload.get('unit', '')}".strip(), C.from_hex(0xFBBF24))
                elif n.kind == "phrase":
                    ws.add_metric(cidx, "NOTES", str(len(n.payload.get("notes") or ())), C.from_hex(0x22C55E))
                ws.add_metric(cidx, "HASH", n.content_hash[:8], C.from_hex(0x94A3B8))

                # World-space hit_region enables right-clicking ANY card at any zoom/pan!
                if self._context_menu is None:
                    sc.hit_region(f"card:{n.id}", x, y, 300.0, 225.0, space="world", capture_drag=False, cursor="pointer")

        # Draw unmistakable world-space selection halo + tag around the active node card (`BUG-020`)
        sel_ov = self.gesso.ScreenCanvas()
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

        # Draw Derivation edges (cyan/amber) + visible structural ref edges (slate-violet)
        for n in nodes:
            to_idx = card_idx_by_id.get(n.id)
            if to_idx is None:
                continue
            deriv_ups = set(g.upstream(n.id, recursive=False))
            for up_id in deriv_ups:
                from_idx = card_idx_by_id.get(up_id)
                if from_idx is not None:
                    ec = C.from_hex(0xF59E0B if g.is_stale(n.id) else 0x38BDF8)
                    ws.add_edge(from_idx, to_idx, ec, 2.5)
            for ref_id in g.upstream(n.id, recursive=False, include_structural=True):
                if ref_id in deriv_ups:
                    continue
                from_idx = card_idx_by_id.get(ref_id)
                if from_idx is not None:
                    ws.add_edge(from_idx, to_idx, C.from_hex(0x6366F1), 1.8)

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
            if self._context_menu is None:
                sc.hit_region(f"node:{sel.id}", ix, iy, iw, 34.0, capture_drag=False)
            sel_title = _display_name(sel)
            if len(sel_title) > 30:
                sel_title = sel_title[:29] + "…"
            sc.text(ix + 12, iy + 34, sel_title, font_size=12.0, bold=True)
            sc.text(ix + 12, iy + 54, f"{sel.kind} · {sel.id} · #{sel.content_hash[:8]}", font_size=10.5, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(
                ix + 12, iy + 72,
                f"Mode: {'mutable' if sel.is_editable else 'derived (immutable)'}",
                font_size=10.5, mono=True,
                color=C.from_hex(0x22C55E if sel.is_editable else 0xF59E0B),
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
                if not self._widget_occluded(r):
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
