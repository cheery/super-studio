"""Native Gesso Protocol v3 + Gestate Zero-GIL Audio Studio UI (`SPEC-014` Phase 2).

Vertical slice (`python3 -m ui --gesso`):
  - Shared persistent Topbar (`SegmentedTabs`, `#bpm` guard, `#key`, Play/Stop, Undo/Redo, status)
  - Lens 1: Composer & Lyrics (GPU Piano Roll `C2..E6`, direct click/drag/resize/right-click,
    instant Gestate `AuditionSynthSlot`, multi-line Finnish Lyrics `TextArea` + live syllable/IPA guard,
    `⚡ Preview Guide` & async serialized `✦ Render`, live `Space` playback + 30 Hz playhead/VU overlay)
  - Lens 5: Provenance Graph (native Gesso `SpatialWorkspace` + `drape-core` semantic-zoom cards,
    directed Bezier dependency wires, `Show hidden`, `Refresh Active Stale`, `Prune Unused`,
    and cross-lens Node Inspector with `Thaw` / `Detach` / `Recompute` / `Delete`)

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


def midi_name(pitch: int) -> str:
    pc = pitch % 12
    octv = (pitch // 12) - 1
    return f"{NOTE_NAMES[pc]}{octv}"


def parse_scale_pcs(key_str: str) -> set[int]:
    parts = key_str.strip().split()
    if not parts:
        return set(MAJOR_INTERVALS)
    tonic_str = parts[0].upper().replace("DB", "C#").replace("EB", "D#").replace("GB", "F#").replace("AB", "G#").replace("BB", "A#")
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
    """In-process Super Studio desktop UI driven by Gesso Protocol v3 + Gestate `LiveAudioEngine`."""

    def __init__(
        self,
        project_dir: Path | str,
        *,
        engines: Mapping[str, AudioEngine] | None = None,
        enable_audio: bool = True,
        start_audio_device: bool = False,
        audio_fade_in: bool = True,
    ) -> None:
        self.gesso = _import_gesso()
        self.controller = StudioApp(project_dir, engines=engines)
        self.audio: LiveAudioEngine | None = None
        if enable_audio:
            self.audio = LiveAudioEngine(fade_in=audio_fade_in)
            if start_audio_device:
                self.audio.start_output()

        self.active_lens: str = "composer"
        self.selected_phrase_id: str | None = None
        self.selected_voice_id: str | None = None
        self.selected_entity_id: str | None = None
        self.selected_realization_id: str | None = None
        self.selected_note_index: int | None = None

        self.seed_value: int = 42
        self.snap_beats: float = 0.5
        self.pr_top_pitch: int = DEFAULT_VIEW_TOP_PITCH
        self.pr_px_per_beat: float = 48.0
        self.show_hidden_nodes: bool = False

        self.is_playing: bool = False
        self.play_mode: str = "melody"  # "melody" | "realization"
        self.status_message: str = "Saved"
        self.render_busy: bool = False
        self.render_status: str = "Idle"

        # Active Piano Roll drag state
        self._pr_drag: dict[str, Any] | None = None
        self._pr_rect: tuple[float, float, float, float] = (16.0, 100.0, 820.0, 500.0)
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

        self._ensure_selections()

        self.notebook = self.gesso.Notebook(
            title=f"Super Studio — {self.controller.project_dir.name}",
            background=self.gesso.Color.from_hex(0x0B1020),
            camera=self.gesso.Camera((260.0, 140.0), 0.72),
            shell_policy=self._policy_for_lens(self.active_lens),
        )
        self._wire_notebook_handlers()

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

    # --- Helpers & State Selection ---

    def _policy_for_lens(self, lens: str) -> Any:
        is_graph = lens == "graph"
        return self.gesso.ShellPolicy(
            show_hud=False,
            show_minimap=is_graph,
            camera_pan=is_graph,
            camera_zoom=is_graph,
            escape_exits=False,
            default_hotkeys=False,
            idle_fps=30 if (is_graph or self.is_playing) else 0,
        )

    def _phrases(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="phrase"))

    def _voices(self) -> list[Node]:
        return list(self.controller.graph.nodes(kind="voice"))

    def _get_bpm(self) -> float:
        bn = self.controller.graph.get_tag_node("project.bpm")
        if bn is not None and bn.kind == "decimal":
            return float(bn.as_decimal())
        return 120.0

    def _get_key(self) -> str:
        kn = self.controller.graph.get_tag_node("project.key")
        if kn is not None and kn.kind == "text":
            return kn.as_text()
        return "C major"

    def _ensure_selections(self) -> None:
        g = self.controller.graph
        phrases = self._phrases()
        if not self.selected_phrase_id or self.selected_phrase_id not in g:
            self.selected_phrase_id = phrases[0].id if phrases else None
        voices = self._voices()
        if not self.selected_voice_id or self.selected_voice_id not in g:
            self.selected_voice_id = voices[0].id if voices else None
        if not self.selected_entity_id or self.selected_entity_id not in g:
            self.selected_entity_id = self.selected_phrase_id or (voices[0].id if voices else None)
        if self.selected_realization_id and self.selected_realization_id not in g:
            self.selected_realization_id = None
        if self.selected_realization_id is None and self.selected_phrase_id:
            reals = self._realizations_for_phrase(self.selected_phrase_id)
            if reals:
                self.selected_realization_id = reals[-1].id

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

    def _set_phrase_lyrics(self, phrase: Node, text: str) -> None:
        lnid = phrase.payload.get("lyrics_node_id")
        if lnid and str(lnid) in self.controller.graph:
            ln = self.controller.graph.get(str(lnid))
            if ln.is_editable:
                p = ln.payload_copy()
                p["value"] = text
                self.controller.update_node(ln.id, {"payload": p})
                self.status_message = "Saved"
                return
        if phrase.is_editable:
            p = phrase.payload_copy()
            p["lyrics_text"] = text
            self.controller.update_node(phrase.id, {"payload": p})
            self.status_message = "Saved"

    def _update_phrase_notes(self, phrase: Node, notes: list[dict[str, Any]]) -> None:
        if not phrase.is_editable:
            self.status_message = "Immutable (Thaw first)"
            return
        p = phrase.payload_copy()
        p["notes"] = notes
        self.controller.update_node(phrase.id, {"payload": p})
        self.status_message = "Saved"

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

    def toggle_playback(self, *, mode: str = "melody") -> None:
        if self.is_playing:
            self.stop_playback()
            return
        self.play_mode = mode
        if self.audio is not None:
            if mode == "realization" and self.selected_realization_id:
                rn = self.controller.graph.get(self.selected_realization_id)
                sha = str(rn.payload.get("audio_sha256", ""))
                if self.controller.blob_store.has(sha):
                    wav_path = self.controller.blob_store.path_for(sha)
                    pcm, _sr = read_audio_file(wav_path)
                    self.audio.publish_scene(
                        channels=[{"key": "take", "audio": pcm}],
                        start_frame=0,
                    )
                    self.audio.set_loop(0, len(pcm))
                else:
                    self._sync_audio_for_melody()
            else:
                self._sync_audio_for_melody()
            self.audio.seek(0)
            self.audio.advancing = True
            self.audio.playing = True
        self.is_playing = True
        self.notebook.shell_policy = self._policy_for_lens(self.active_lens)
        self.notebook.ctx.patch_overlay("live_transport", self._build_transport_overlay())

    def stop_playback(self) -> None:
        self.is_playing = False
        if self.audio is not None:
            # Keep `playing=True, advancing=False` so instant Piano Roll audition keeps sounding!
            self.audio.advancing = False
            self.audio.seek(0)
            self.audio.publish_scene(channels=[], notes=[], start_frame=0)
        self.notebook.shell_policy = self._policy_for_lens(self.active_lens)
        self.notebook.ctx.patch_overlay("live_transport", [])

    def step_playback_headless(self, frames: int = 12000) -> dict[str, Any]:
        """Advance `LiveAudioEngine` deterministically in headless tests and return meter snapshot."""
        if self.audio is None:
            return {"position_sec": 0.0, "master_peak": 0.0}
        _ = self.audio.fill(frames)
        meters = self.audio.poll_meters()
        return meters

    def _build_transport_overlay(self, meters: Mapping[str, Any] | None = None) -> Any:
        ov = self.gesso.ScreenCanvas()
        if not self.is_playing:
            return ov
        m = dict(meters) if meters is not None else (self.audio.poll_meters() if self.audio else {})
        pos_sec = float(m.get("position_sec", 0.0))
        peak = max(0.0, min(1.0, float(m.get("master_peak", 0.0))))
        bpm = self._get_bpm()
        beat = pos_sec * bpm / 60.0

        # Cyan vertical playhead inside Piano Roll when in Lens 1
        if self.active_lens == "composer":
            px, py, pw, ph = self._pr_rect
            grid_x = px + KEY_RAIL_W
            grid_w = max(40.0, pw - KEY_RAIL_W)
            hx = grid_x + beat * self.pr_px_per_beat
            if grid_x <= hx <= grid_x + grid_w:
                ov.rounded_rect(
                    hx - 1.5,
                    py + PR_HEADER_H,
                    3.0,
                    ph - PR_HEADER_H,
                    fill=self.gesso.Color.from_hex(0x22D3EE),
                )

        # Compact live master VU bar in topbar
        vw, _vh = self.notebook.ctx.viewport
        meter_x = min(vw - 90.0, 910.0)
        ov.rounded_rect(
            meter_x, 15.0, 76.0, 14.0, corner_radius=4.0,
            fill=self.gesso.Color.from_hex(0x0F172A),
            border_width=1.0,
            border_color=self.gesso.Color.from_hex(0x334155),
        )
        fill_w = max(2.0, 72.0 * peak)
        ov.rounded_rect(
            meter_x + 2.0, 17.0, fill_w, 10.0, corner_radius=3.0,
            fill=self.gesso.Color.from_hex(0xEF4444 if peak > 0.92 else 0x22C55E),
        )
        return ov

    # --- Background Serialized Render Worker (Trap T06) ---

    def enqueue_render(self, *, engine_id: str | None = None, async_mode: bool = True) -> None:
        phrase = self._active_phrase()
        voice = self._active_voice()
        if phrase is None or voice is None:
            self.notebook.ctx.toast("Select a phrase and voice first")
            return
        job = {
            "phrase_id": phrase.id,
            "voice_id": voice.id,
            "seed": self.seed_value,
            "engine_id": engine_id,
        }
        if not async_mode:
            self._execute_render_job(job, push=False)
            return
        if self.render_busy:
            self.notebook.ctx.toast("Render already queued (single-GPU T06 guard)")
        self.render_busy = True
        self.render_status = f"Rendering ({engine_id or voice.payload.get('engine_id', 'auto')})..."
        self._render_queue.put(job)

    def _render_worker_loop(self) -> None:
        while True:
            job = self._render_queue.get()
            if job is None:
                return
            self._execute_render_job(job, push=True)

    def _execute_render_job(self, job: dict[str, Any], *, push: bool) -> None:
        try:
            res = self.controller.command_render(job)
            node_d = res["node"]
            self.selected_realization_id = str(node_d["id"])
            self.selected_entity_id = self.selected_realization_id
            hit = " (cache hit)" if res.get("cache_hit") else ""
            self.render_status = f"Ready{hit}"
            self._last_render_error = None
            if push:
                self.notebook.push_toast(f"Rendered {node_d.get('label') or node_d['id']}{hit}")
                self.notebook.push_update()
            else:
                self.notebook.ctx.toast(f"Rendered {node_d.get('label') or node_d['id']}{hit}")
        except Exception as exc:
            msg = f"Render failed: {exc}"
            self.render_status = "Render Error"
            self._last_render_error = msg
            if push:
                self.notebook.push_toast(msg)
                self.notebook.push_update()
            else:
                self.notebook.ctx.toast(msg)
        finally:
            self.render_busy = False

    # --- Piano Roll Coordinate Mapping ---

    def _pr_geometry(self, vw: float, vh: float) -> tuple[float, float, float, float]:
        right_w = max(310.0, min(390.0, vw * 0.30))
        pr_x = 12.0
        pr_y = 94.0
        pr_w = max(360.0, vw - right_w - 32.0)
        pr_h = max(260.0, vh - pr_y - 54.0)
        self._pr_rect = (pr_x, pr_y, pr_w, pr_h)
        return self._pr_rect

    def _local_to_beat_pitch(self, lx: float, ly: float) -> tuple[float, int]:
        _px, _py, _pw, ph = self._pr_rect
        row_h = max(12.0, (ph - PR_HEADER_H) / VISIBLE_PITCH_ROWS)
        beat = max(0.0, (lx - KEY_RAIL_W) / max(12.0, self.pr_px_per_beat))
        row_idx = int(math.floor((ly - PR_HEADER_H) / row_h))
        pitch = max(MIN_PITCH, min(MAX_PITCH, self.pr_top_pitch - row_idx))
        return beat, pitch

    def _snap(self, beat: float) -> float:
        s = max(0.0625, self.snap_beats)
        return max(0.0, round(beat / s) * s)

    def _hit_test_note(
        self, notes: list[dict[str, Any]], lx: float, ly: float
    ) -> tuple[int, str] | None:
        _px, _py, _pw, ph = self._pr_rect
        row_h = max(12.0, (ph - PR_HEADER_H) / VISIBLE_PITCH_ROWS)
        for idx in range(len(notes) - 1, -1, -1):
            nt = notes[idx]
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            ny = PR_HEADER_H + row * row_h
            nx = KEY_RAIL_W + float(nt.get("start_beat", 0.0)) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            if nx <= lx <= nx + nw and ny <= ly <= ny + row_h:
                mode = "resize" if (nx + nw - lx) <= min(12.0, nw * 0.35) else "move"
                return idx, mode
        return None

    # --- Event Wiring ---

    def _wire_notebook_handlers(self) -> None:
        nb = self.notebook

        @nb.on_change("lens_tabs")
        def _on_lens_change(ctx: Any) -> None:
            new_lens = str(ctx.value("lens_tabs"))
            if new_lens in ("composer", "graph"):
                self.active_lens = new_lens
                ctx.set_shell_policy(self._policy_for_lens(new_lens))

        @nb.on_change("bpm_input")
        def _on_bpm_change(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            raw = str(ev.get("value", "")).strip()
            bn = self.controller.graph.get_tag_node("project.bpm")
            if bn is None:
                return
            try:
                val = Decimal(raw)
                self.controller.update_node(bn.id, {"payload": {"value": val, "unit": "bpm"}})
                ctx.toast(f"BPM set to {val}")
            except Exception as exc:
                ctx.toast(f"Invalid BPM: {exc}")

        @nb.on_click("btn_play")
        def _on_btn_play(_ctx: Any) -> None:
            self.toggle_playback(mode="melody")

        @nb.on_click("btn_play_take")
        def _on_btn_play_take(_ctx: Any) -> None:
            self.toggle_playback(mode="realization")

        @nb.on_click("btn_undo")
        def _on_undo(ctx: Any) -> None:
            res = self.controller.undo()
            self._ensure_selections()
            ctx.toast("Undid last action" if res["changed"] else "Nothing to undo")

        @nb.on_click("btn_redo")
        def _on_redo(ctx: Any) -> None:
            res = self.controller.redo()
            self._ensure_selections()
            ctx.toast("Redid action" if res["changed"] else "Nothing to redo")

        @nb.on_change("phrase_sel")
        def _on_phrase_sel(ctx: Any) -> None:
            pid = str(ctx.value("phrase_sel"))
            if pid in self.controller.graph:
                self.selected_phrase_id = pid
                self.selected_entity_id = pid
                self.selected_note_index = None
                reals = self._realizations_for_phrase(pid)
                self.selected_realization_id = reals[-1].id if reals else None

        @nb.on_change("phrase_rename")
        def _on_phrase_rename(ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("submitted"):
                return
            phrase = self._active_phrase()
            if phrase is not None:
                self.controller.rename_node(phrase.id, {"name": str(ev.get("value", "")).strip()})
                ctx.toast("Renamed phrase (zero-stale)")

        @nb.on_click("btn_new_phrase")
        def _on_new_phrase(ctx: Any) -> None:
            n = len(self._phrases()) + 1
            res = self.controller.create_node({
                "kind": "phrase",
                "name": f"Phrase {n}",
                "label": f"Phrase {n}",
                "payload": {
                    "name": f"Phrase {n}",
                    "length_bars": 4,
                    "notes": [],
                    "lyrics_text": "[Chorus]\n",
                    "language": "fi",
                },
            })
            self.selected_phrase_id = str(res["node"]["id"])
            self.selected_entity_id = self.selected_phrase_id
            self.selected_realization_id = None
            ctx.toast(f"Created Phrase {n}")

        @nb.on_click("btn_detect_key")
        def _on_detect_key(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is None:
                return
            res = self.controller.command_detect_key({"phrase_id": phrase.id, "bind_project_key": True})
            ctx.toast(f"Detected key: {res['key']} -> #project.key")

        @nb.on_click("btn_thaw_phrase")
        def _on_thaw_phrase(ctx: Any) -> None:
            phrase = self._active_phrase()
            if phrase is not None and not phrase.is_editable:
                res = self.controller.thaw_node(phrase.id, {})
                self.selected_phrase_id = str(res["node"]["id"])
                self.selected_entity_id = self.selected_phrase_id
                ctx.toast(f"Thawed mutable copy: {self.selected_phrase_id}")

        @nb.on_change("voice_sel")
        def _on_voice_sel(ctx: Any) -> None:
            vid = str(ctx.value("voice_sel"))
            if vid in self.controller.graph:
                self.selected_voice_id = vid

        @nb.on_change("snap_sel")
        def _on_snap_sel(ctx: Any) -> None:
            try:
                self.snap_beats = float(ctx.value("snap_sel"))
            except ValueError:
                pass

        @nb.on_change("seed_input")
        def _on_seed_change(_ctx: Any, ev: dict[str, Any]) -> None:
            try:
                self.seed_value = int(str(ev.get("value", "42")).strip())
            except ValueError:
                pass

        @nb.on_click("btn_roll_seed")
        def _on_roll_seed(ctx: Any) -> None:
            self.seed_value = random.randint(1, 99999)
            ctx.toast(f"Seed rolled: {self.seed_value}")

        @nb.on_click("btn_preview_guide")
        def _on_preview_guide(_ctx: Any) -> None:
            self.enqueue_render(engine_id="guide_synth", async_mode=False)

        @nb.on_click("btn_render_voice")
        def _on_render_voice(_ctx: Any) -> None:
            self.enqueue_render(engine_id=None, async_mode=True)

        @nb.on_change("lyrics_area")
        def _on_lyrics_change(_ctx: Any, ev: dict[str, Any]) -> None:
            phrase = self._active_phrase()
            if phrase is not None:
                self._set_phrase_lyrics(phrase, str(ev.get("value", "")))

        # --- Lens 5 Provenance Graph actions ---

        @nb.on_change("chk_show_hidden")
        def _on_toggle_hidden(ctx: Any) -> None:
            self.show_hidden_nodes = bool(ctx.value("chk_show_hidden"))

        @nb.on_click("btn_refresh_stale")
        def _on_refresh_stale(ctx: Any) -> None:
            res = self.controller.recompute_all_stale({"active_only": True})
            ctx.toast(f"Refreshed {len(res['refreshed_ids'])} active stale node(s)")

        @nb.on_click("btn_prune_unused")
        def _on_prune_unused(ctx: Any) -> None:
            res = self.controller.prune_unused_takes()
            self._ensure_selections()
            ctx.toast(f"Pruned {len(res['pruned_ids'])} unused take(s)")

        @nb.on_click("btn_insp_thaw")
        def _on_insp_thaw(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                n = self.controller.graph.get(nid)
                if not n.is_editable:
                    res = self.controller.thaw_node(nid, {})
                    new_id = str(res["node"]["id"])
                    self.selected_entity_id = new_id
                    if res["node"]["kind"] == "phrase":
                        self.selected_phrase_id = new_id
                    ctx.toast(f"Thawed -> {new_id}")

        @nb.on_click("btn_insp_detach")
        def _on_insp_detach(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph and self.controller.graph.get(nid).is_thawed:
                self.controller.detach_thaw(nid)
                ctx.toast(f"Detached thaw origin on {nid}")

        @nb.on_click("btn_insp_recompute")
        def _on_insp_recompute(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph and self.controller.graph.get(nid).is_derived:
                res = self.controller.recompute_node(nid)
                ctx.toast(f"Recomputed {len(res['refreshed_ids'])} node(s)")

        @nb.on_click("btn_insp_delete")
        def _on_insp_delete(ctx: Any) -> None:
            nid = self.selected_entity_id
            if nid and nid in self.controller.graph:
                try:
                    self.controller.delete_node(nid, cascade=False)
                    self.selected_entity_id = None
                    self._ensure_selections()
                    ctx.toast(f"Deleted {nid} (Ctrl+Z undoable)")
                except Exception as exc:
                    ctx.toast(f"Cannot delete: {exc}")

        @nb.on_event("card_select")
        def _on_card_select(_ctx: Any, ev: dict[str, Any]) -> None:
            cid = ev.get("card_id")
            if cid and str(cid) in self.controller.graph:
                self.selected_entity_id = str(cid)
                node = self.controller.graph.get(self.selected_entity_id)
                if node.kind == "phrase":
                    self.selected_phrase_id = node.id
                elif node.kind == "voice":
                    self.selected_voice_id = node.id
                elif node.kind == "realization":
                    self.selected_realization_id = node.id

        # --- Piano Roll Pointer / Wheel / Key handlers ---

        @nb.on_event("pointer_down")
        def _on_pointer_down(ctx: Any, ev: dict[str, Any]) -> None:
            if ev.get("region_id") != "piano_roll":
                return
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            lx, ly = float(loc[0]), float(loc[1])
            phrase = self._active_phrase()
            if phrase is None:
                return
            notes = [dict(n) for n in (phrase.payload.get("notes") or [])]

            # Left piano keyboard rail: audition pitch immediately
            if lx < KEY_RAIL_W:
                _, pitch = self._local_to_beat_pitch(KEY_RAIL_W + 4.0, ly)
                if self.audio is not None:
                    self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.35)
                return

            hit = self._hit_test_note(notes, lx, ly)
            btn = str(ev.get("button", "left"))
            if btn == "right":
                if hit is not None and phrase.is_editable:
                    notes.pop(hit[0])
                    self.selected_note_index = None
                    self._update_phrase_notes(phrase, notes)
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
                }
                if self.audio is not None:
                    self.audio.audition_note(int(nt.get("pitch", 60)), velocity=0.8, duration_sec=0.25)
                return

            # Empty grid click: add note snapped to grid
            if not phrase.is_editable:
                ctx.toast("Phrase is derived/immutable — click Thaw to edit")
                return
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            snapped_beat = self._snap(beat)
            new_note = {
                "start_beat": snapped_beat,
                "dur_beats": max(self.snap_beats, 0.5),
                "pitch": pitch,
                "velocity": 96,
            }
            notes.append(new_note)
            self.selected_note_index = len(notes) - 1
            self._update_phrase_notes(phrase, notes)
            if self.audio is not None:
                self.audio.audition_note(pitch, velocity=0.85, duration_sec=0.3)
            self._pr_drag = {
                "mode": "move",
                "note_index": self.selected_note_index,
                "orig_start": snapped_beat,
                "orig_dur": new_note["dur_beats"],
                "orig_pitch": pitch,
                "start_beat": beat,
                "last_pitch": pitch,
            }

        @nb.on_event("pointer_move")
        def _on_pointer_move(_ctx: Any, ev: dict[str, Any]) -> None:
            if not ev.get("dragging") or ev.get("region_id") != "piano_roll" or not self._pr_drag:
                return
            loc = ev.get("local")
            if not isinstance(loc, list) or len(loc) < 2:
                return
            phrase = self._active_phrase()
            if phrase is None or not phrase.is_editable:
                return
            notes = [dict(n) for n in (phrase.payload.get("notes") or [])]
            idx = int(self._pr_drag["note_index"])
            if not (0 <= idx < len(notes)):
                return
            lx, ly = float(loc[0]), float(loc[1])
            beat, pitch = self._local_to_beat_pitch(lx, ly)
            mode = str(self._pr_drag["mode"])
            if mode == "resize":
                raw_end = max(self._pr_drag["orig_start"] + self.snap_beats, beat)
                new_dur = max(self.snap_beats, self._snap(raw_end - self._pr_drag["orig_start"]))
                if abs(new_dur - _note_dur(notes[idx])) > 1e-6:
                    notes[idx]["dur_beats"] = new_dur
                    self._update_phrase_notes(phrase, notes)
            else:
                delta_b = beat - float(self._pr_drag["start_beat"])
                new_start = self._snap(max(0.0, float(self._pr_drag["orig_start"]) + delta_b))
                changed = (
                    abs(new_start - float(notes[idx].get("start_beat", 0.0))) > 1e-6
                    or pitch != int(notes[idx].get("pitch", 60))
                )
                if changed:
                    notes[idx]["start_beat"] = new_start
                    notes[idx]["pitch"] = pitch
                    self._update_phrase_notes(phrase, notes)
                    if pitch != int(self._pr_drag["last_pitch"]):
                        self._pr_drag["last_pitch"] = pitch
                        if self.audio is not None:
                            self.audio.audition_note(pitch, velocity=0.8, duration_sec=0.22)

        @nb.on_event("pointer_up")
        def _on_pointer_up(_ctx: Any, _ev: dict[str, Any]) -> None:
            self._pr_drag = None

        @nb.on_event("wheel")
        def _on_wheel(_ctx: Any, ev: dict[str, Any]) -> None:
            if ev.get("region_id") != "piano_roll":
                return
            dy = float(ev.get("dy", 0.0))
            mods = ev.get("modifiers") or {}
            if mods.get("shift") or mods.get("ctrl"):
                self.pr_px_per_beat = max(24.0, min(110.0, self.pr_px_per_beat * (1.12 if dy > 0 else 0.89)))
            else:
                step = 2 if dy > 0 else -2
                min_top = MIN_PITCH + VISIBLE_PITCH_ROWS - 1
                self.pr_top_pitch = max(min_top, min(MAX_PITCH, self.pr_top_pitch + step))

        @nb.on_event("key")
        def _on_key(ctx: Any, ev: dict[str, Any]) -> None:
            key = str(ev.get("key", ""))
            mods = ev.get("modifiers") or {}
            ctrl = bool(mods.get("ctrl") or mods.get("meta"))
            shift = bool(mods.get("shift"))

            if ctrl and key.lower() == "z":
                if shift:
                    self.controller.redo()
                else:
                    self.controller.undo()
                self._ensure_selections()
                return
            if ctrl and key.lower() == "y":
                self.controller.redo()
                self._ensure_selections()
                return

            if key == "Space":
                self.toggle_playback(mode="melody")
                return

            if key in ("Delete", "Backspace") and self.active_lens == "composer":
                phrase = self._active_phrase()
                if phrase is not None and phrase.is_editable and self.selected_note_index is not None:
                    notes = [dict(n) for n in (phrase.payload.get("notes") or [])]
                    if 0 <= self.selected_note_index < len(notes):
                        notes.pop(self.selected_note_index)
                        self.selected_note_index = None
                        self._update_phrase_notes(phrase, notes)
                        ctx.toast("Deleted selected note")

        @nb.render
        def _render(ctx: Any) -> Any:
            return self._render_studio(ctx)

    # --- Rendering (Topbar + Lens 1 / Lens 5) ---

    def _render_studio(self, ctx: Any) -> Any:
        self._ensure_selections()
        vw, vh = float(ctx.viewport[0]), float(ctx.viewport[1])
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
        sc.text(132, 17, self.status_message, font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))

        nb.segmented_tabs(
            "lens_tabs",
            [("composer", "1 · Composer & Lyrics"), ("graph", "5 · Provenance Graph")],
            value=self.active_lens,
            rect=(210, 9, 360, 32),
        )

        # #bpm + #key chips
        sc.text(584, 17, "#bpm", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
        nb.text_input(
            "bpm_input",
            "",
            value=f"{self._get_bpm():.0f}",
            placeholder="120",
            rect=(622, 11, 56, 28),
        )
        sc.rounded_rect(
            686, 11, 108, 28, corner_radius=5,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x334155),
        )
        sc.text(694, 18, f"#key {self._get_key()}", font_size=11.0, mono=True, color=C.from_hex(0xE2E8F0))

        nb.button(
            "btn_play",
            "■ Stop" if self.is_playing else "▶ Play",
            accent=C.from_hex(0xEF4444 if self.is_playing else 0x22C55E),
            rect=(804, 11, 86, 28),
        )
        nb.button("btn_undo", "↶ Undo", accent=C.from_hex(0x64748B), rect=(vw - 178, 11, 78, 28))
        nb.button("btn_redo", "↷ Redo", accent=C.from_hex(0x64748B), rect=(vw - 92, 11, 78, 28))

        if self.active_lens == "graph":
            return self._render_graph_lens(ctx, vw, vh)
        self._render_composer_lens(ctx, vw, vh)
        return None

    def _render_composer_lens(self, ctx: Any, vw: float, vh: float) -> None:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        phrase = self._active_phrase()
        voice = self._active_voice()

        # Subbar backdrop
        sc.rounded_rect(
            12, 52, vw - 24, 36, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        phrase_opts = [(p.id, _display_name(p)) for p in self._phrases()]
        nb.dropdown(
            "phrase_sel",
            "Phrase",
            phrase_opts,
            value=phrase.id if phrase else "",
            rect=(18, 56, 210, 28),
        )
        nb.text_input(
            "phrase_rename",
            "",
            value=_display_name(phrase) if phrase else "",
            placeholder="Rename phrase...",
            rect=(234, 56, 130, 28),
        )
        nb.button("btn_new_phrase", "+ Phrase", accent=C.from_hex(0x38BDF8), rect=(370, 56, 78, 28))
        nb.button("btn_detect_key", "Key→#key", accent=C.from_hex(0x818CF8), rect=(454, 56, 86, 28))

        if phrase is not None and not phrase.is_editable:
            nb.button("btn_thaw_phrase", "Thaw Copy", accent=C.from_hex(0xF59E0B), rect=(546, 56, 86, 28))

        voice_opts = [
            (v.id, (_display_name(v)[:20] + "…") if len(_display_name(v)) > 21 else _display_name(v))
            for v in self._voices()
        ]
        nb.dropdown(
            "voice_sel",
            "Voice",
            voice_opts,
            value=voice.id if voice else "",
            rect=(vw - 566, 56, 200, 28),
        )
        nb.dropdown(
            "snap_sel",
            "Snap",
            [("0.25", "1/16"), ("0.5", "1/8"), ("1.0", "1/4"), ("2.0", "1/2")],
            value=f"{self.snap_beats}",
            rect=(vw - 360, 56, 86, 28),
        )
        nb.text_input("seed_input", "", value=str(self.seed_value), rect=(vw - 268, 56, 50, 28))
        nb.button("btn_roll_seed", "Rnd", accent=C.from_hex(0x64748B), rect=(vw - 214, 56, 40, 28))
        nb.button("btn_preview_guide", "⚡ Guide", accent=C.from_hex(0x22C55E), rect=(vw - 168, 56, 74, 28))
        nb.button("btn_render_voice", "✦ Render", accent=C.from_hex(0xA855F7), rect=(vw - 88, 56, 76, 28))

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
        sc.text(
            px + 10, py + 7,
            f"Piano Roll ({midi_name(self.pr_top_pitch - VISIBLE_PITCH_ROWS + 1)}..{midi_name(self.pr_top_pitch)}) · {len(notes)} notes · {length_bars:.0f} bars",
            font_size=12.0, bold=True, color=C.from_hex(0xE2E8F0),
        )

        # Clip inner grid + notes cleanly
        sc.push_clip(px + 1, py + PR_HEADER_H, pw - 2, ph - PR_HEADER_H - 1)
        row_h = max(12.0, (ph - PR_HEADER_H) / VISIBLE_PITCH_ROWS)
        in_scale = parse_scale_pcs(self._get_key())
        grid_x = px + KEY_RAIL_W
        grid_w = max(40.0, pw - KEY_RAIL_W)

        for r in range(VISIBLE_PITCH_ROWS):
            pitch = self.pr_top_pitch - r
            ry = py + PR_HEADER_H + r * row_h
            pc = pitch % 12
            is_black = pc in BLACK_PCS
            in_key = pc in in_scale
            # Piano keyboard key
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
            # Row background tinted by in-scale key membership
            row_col = (
                C.from_hex(0x132036)
                if in_key and not is_black
                else (C.from_hex(0x0E1728) if in_key else C.from_hex(0x090F1C))
            )
            sc.rounded_rect(grid_x, ry, grid_w, row_h - 1, fill=row_col)

        # Vertical beat/bar lines
        b = 0.0
        while b <= total_beats + 0.01:
            bx = grid_x + b * self.pr_px_per_beat
            if bx > px + pw:
                break
            is_bar = abs(b % 4.0) < 1e-6
            sc.rounded_rect(
                bx, py + PR_HEADER_H, 1.5 if is_bar else 1.0, ph - PR_HEADER_H,
                fill=C.from_hex(0x334155 if is_bar else 0x1E293B),
            )
            b += 1.0

        # Draw canonical phrase notes
        for idx, nt in enumerate(notes):
            pitch = int(nt.get("pitch", 60))
            row = self.pr_top_pitch - pitch
            if not (0 <= row < VISIBLE_PITCH_ROWS):
                continue
            nx = grid_x + float(nt.get("start_beat", 0.0)) * self.pr_px_per_beat
            nw = max(10.0, _note_dur(nt) * self.pr_px_per_beat)
            ny = py + PR_HEADER_H + row * row_h + 1.0
            nh = max(6.0, row_h - 3.0)
            is_sel = self.selected_note_index == idx
            sc.rounded_rect(
                nx, ny, nw, nh, corner_radius=4.0,
                fill=C.from_hex(0x0EA5E9 if is_sel else 0x0284C7),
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

        # Register interactive Piano Roll hit_region (capture_drag + capture_wheel)
        sc.hit_region(
            "piano_roll", px, py, pw, ph,
            capture_drag=True, capture_wheel=True, cursor="crosshair",
        )

        # --- Bottom Realization Status Bar ---
        bar_y = py + ph + 8.0
        sc.rounded_rect(
            px, bar_y, pw, 34.0, corner_radius=6,
            fill=C.from_hex(0x111827), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        if self.selected_realization_id and self.selected_realization_id in self.controller.graph:
            rn = self.controller.graph.get(self.selected_realization_id)
            dur_s = float(rn.payload.get("duration_sec", 0.0))
            eng_id = str(rn.payload.get("engine_id", "?"))
            stale_txt = " · STALE" if self.controller.graph.is_stale(rn.id) else ""
            sc.text(
                px + 12, bar_y + 10,
                f"Take: {_display_name(rn)} ({eng_id}, {dur_s:.1f}s){stale_txt} · {self.render_status}",
                font_size=11.5, mono=True, color=C.from_hex(0xE2E8F0),
            )
            nb.button("btn_play_take", "▶ Play Take", accent=C.from_hex(0x38BDF8), rect=(px + pw - 108, bar_y + 3, 98, 28))
        else:
            sc.text(
                px + 12, bar_y + 10,
                f"No take yet — click ⚡ Guide or ✦ Render · Status: {self.render_status}",
                font_size=11.5, mono=True, color=C.from_hex(0x94A3B8),
            )

        # --- Right Dock: Finnish Lyrics & Syllable Guard ---
        rx = px + pw + 12.0
        rw = max(280.0, vw - rx - 12.0)
        sc.rounded_rect(
            rx, py, rw, ph + 42.0, corner_radius=8,
            fill=C.from_hex(0x0F172A), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        lyrics_text = self._phrase_lyrics(phrase) if phrase else ""
        report = align_lyrics_to_notes(lyrics_text, notes)
        syls = syllabify_text(lyrics_text)
        ipa = text_to_ipa(lyrics_text)

        sc.text(rx + 12, py + 10, "Finnish Lyrics & Syllable Guard", font_size=12.5, bold=True)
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

        ta_h = max(140.0, ph * 0.44)
        nb.text_area(
            "lyrics_area",
            "",
            value=lyrics_text,
            placeholder="[Chorus]\nKirjoita suomenkieliset lyriikat...",
            rect=(rx + 10, py + 36, rw - 20, ta_h),
        )

        info_y = py + 44 + ta_h
        sc.text(
            rx + 12, info_y,
            f"Syllables ({len(syls)}): {' · '.join(syls[:14])}" if syls else "Syllables: —",
            font_size=11.0, mono=True, color=C.from_hex(0x38BDF8), max_width=rw - 24,
        )
        sc.text(
            rx + 12, info_y + 34,
            f"IPA: {ipa[:88]}" if ipa else "IPA: —",
            font_size=11.0, mono=True, color=C.from_hex(0xCBD5E1), max_width=rw - 24,
        )
        if report.warnings:
            sc.rounded_rect(
                rx + 10, info_y + 72, rw - 20, 34, corner_radius=5,
                fill=C(127, 29, 29, 210), border_width=1.0, border_color=C.from_hex(0xF87171),
            )
            sc.text(
                rx + 16, info_y + 80,
                str(report.warnings[0])[:64],
                font_size=10.5, mono=True, color=C.from_hex(0xFECACA), max_width=rw - 32,
            )
        if voice is not None:
            vy = py + ph - 36.0
            sc.rounded_rect(
                rx + 10, vy, rw - 20, 66.0, corner_radius=6,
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

    def _render_graph_lens(self, ctx: Any, vw: float, vh: float) -> Any:
        nb = self.notebook
        sc = ctx.screen
        C = self.gesso.Color
        g = self.controller.graph
        state = self.controller.get_state()

        # Subbar
        sc.rounded_rect(
            12, 52, vw - 24, 36, corner_radius=7,
            fill=C.from_hex(0x0F172A), border_width=1.0, border_color=C.from_hex(0x1E293B),
        )
        nb.button(
            "btn_refresh_stale",
            f"↻ Active Stale ({len(state['active_stale_nodes'])})",
            accent=C.from_hex(0xA855F7),
            rect=(18, 56, 150, 28),
        )
        nb.button(
            "btn_prune_unused",
            f"× Prune ({len(state['unused_takes'])})",
            accent=C.from_hex(0x64748B),
            rect=(176, 56, 118, 28),
        )
        nb.toggle(
            "chk_show_hidden",
            f"Show hidden ({state['unnamed_count']})",
            value=self.show_hidden_nodes,
            rect=(306, 56, 200, 28),
        )

        # Build native Gesso `Workspace` of Drape cards for Provenance Graph
        ws = self.gesso.Workspace()
        nodes = [
            n for n in g.nodes()
            if self.show_hidden_nodes or n.is_named or n.kind in ("phrase", "voice", "realization", "track", "mix_board")
        ]
        # Group into clean topological columns by depth
        depth_map: dict[str, int] = {}
        for nid in g.topological_order():
            ups = g.upstream(nid, recursive=False)
            depth_map[nid] = (max((depth_map.get(u, 0) for u in ups), default=-1) + 1)

        col_counts: dict[int, int] = {}
        card_idx_by_id: dict[str, int] = {}
        for n in nodes:
            col = depth_map.get(n.id, 0)
            idx_in_col = col_counts.get(col, 0)
            col_counts[col] = idx_in_col + 1
            sub_col = idx_in_col // 3
            row = idx_in_col % 3
            x = col * 370.0 + sub_col * 330.0
            y = row * 255.0
            stale = g.is_stale(n.id)
            status = "fault" if stale else ("frozen" if n.is_derived else "running")
            cidx = ws.add_card(
                n.id,
                _display_name(n),
                f"{n.kind} · {n.id}",
                x, y, 300.0, 225.0,
                status=status,
            )
            card_idx_by_id[n.id] = cidx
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
            ws.add_metric(cidx, "HASH", n.content_hash[:8], C.from_hex(0x94A3B8))

        for n in nodes:
            to_idx = card_idx_by_id.get(n.id)
            if to_idx is None:
                continue
            for up_id in g.upstream(n.id, recursive=False):
                from_idx = card_idx_by_id.get(up_id)
                if from_idx is not None:
                    ec = C.from_hex(0xF59E0B if g.is_stale(n.id) else 0x38BDF8)
                    ws.add_edge(from_idx, to_idx, ec, 2.5)

        # Right-side Node Inspector panel (screen-pinned with bottom clearance for corner minimap)
        iw = 310.0
        ix = vw - iw - 12.0
        iy = 96.0
        ih = max(240.0, vh - iy - 182.0)
        sc.rounded_rect(
            ix, iy, iw, ih, corner_radius=8,
            fill=C(15, 23, 42, 240), border_width=1.2, border_color=C.from_hex(0x334155),
        )
        sc.text(ix + 12, iy + 10, "Node Inspector", font_size=13.0, bold=True)
        sel = g.get(self.selected_entity_id) if (self.selected_entity_id and self.selected_entity_id in g) else None
        if sel is None:
            sc.text(ix + 12, iy + 40, "Click any node card to inspect.", font_size=11.5, color=C.from_hex(0x94A3B8))
        else:
            sc.text(ix + 12, iy + 36, f"Name: {_display_name(sel)}", font_size=12.0, bold=True, max_width=iw - 24)
            sc.text(ix + 12, iy + 58, f"ID: {sel.id}", font_size=11.0, mono=True, color=C.from_hex(0x94A3B8))
            sc.text(ix + 12, iy + 78, f"Kind: {sel.kind}", font_size=11.0, mono=True, color=C.from_hex(0x38BDF8))
            sc.text(ix + 12, iy + 98, f"Hash: {sel.content_hash[:16]}", font_size=10.5, mono=True, color=C.from_hex(0xCBD5E1))
            sc.text(
                ix + 12, iy + 118,
                f"Mutable: {'yes' if sel.is_editable else 'immutable (derived)'}",
                font_size=11.0, mono=True,
                color=C.from_hex(0x22C55E if sel.is_editable else 0xF59E0B),
            )
            tags = g.tags_for_node(sel.id)
            sc.text(
                ix + 12, iy + 138,
                f"Tags: {', '.join(tags) if tags else '—'}",
                font_size=11.0, mono=True, color=C.from_hex(0xE2E8F0), max_width=iw - 24,
            )
            by = iy + 172.0
            if not sel.is_editable:
                nb.button("btn_insp_thaw", "Thaw Editable Copy", accent=C.from_hex(0xF59E0B), rect=(ix + 12, by, iw - 24, 30))
                by += 38.0
            if sel.is_derived:
                nb.button("btn_insp_recompute", "↻ Recompute Node", accent=C.from_hex(0x38BDF8), rect=(ix + 12, by, iw - 24, 30))
                by += 38.0
            if sel.is_thawed:
                nb.button("btn_insp_detach", "Detach Thaw Origin", accent=C.from_hex(0x818CF8), rect=(ix + 12, by, iw - 24, 30))
                by += 38.0
            nb.button("btn_insp_delete", "× Delete Node", accent=C.from_hex(0xEF4444), rect=(ix + 12, by, iw - 24, 30))

        return ws

    # --- Live Desktop Launch ---

    def _meter_push_loop(self) -> None:
        while not self._stop_meter_ev.is_set():
            if self.is_playing and self.audio is not None:
                meters = self.audio.poll_meters()
                self.notebook.push_overlay("live_transport", self._build_transport_overlay(meters))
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
