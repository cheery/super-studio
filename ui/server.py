"""Zero-dependency HTTP API & `StudioApp` controller for Super Studio (`ui/server.py`).

Runs on Python stdlib `ThreadingHTTPServer` (`python3 -m ui --port 8787`),
backing the 3-Lens Studio UI (Composer & Lyrics, Provenance Graph, Mixer + FX Rack)
directly over `core.ProvenanceGraph`, `engine.AudioBlobStore`, and `engine.StudioRunner`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
import threading
import urllib.parse
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

from core import (
    CycleError,
    DuplicateNodeError,
    EmptyLyricsError,
    ExternalSyncDiff,
    ImmutableNodeError,
    InvalidThawError,
    MissingNodeError,
    Node,
    NodeInUseError,
    OverlappingAutomationError,
    PayloadValidationError,
    ProvenanceGraph,
    UnknownNodeKindError,
)
from engine.acestep_bridge import AceStepEngine
from engine.finnish import align_lyrics_to_notes, syllabify_text, text_to_ipa
from engine.mixer_dsp import FX_ROLE_PRESETS
from engine.protocol import AudioEngine, GuideSynthEngine
from engine.registry import list_available_adapters
from engine.bundle import audit_project, bundle_project
from engine.project_io import (
    build_clean_starter_graph, default_projects_root, export_project_outputs, list_projects, next_sketch_project_name,
    record_recent_project, replace_recent_project, resolve_new_project_dir, resolve_open_project_dir, resolve_rename_project_dir,
)
from engine.runner import StudioRunner
from engine.sampler_engine import SamplerEngine
from engine.stem_engine import DEFAULT_STEM_MODEL_REF, StemSynthEngine
from engine.stem_planner import STEM_INSTRUMENTS, resolve_stem_instrument
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine, default_svs_search_roots
from engine.wasm_cartridge import default_wasm_search_roots, discover_cartridges, import_sswasm_archive, resolve_cartridge, set_project_wasm_search_root
from engine.wasm_fx import set_project_wasm_fx_search_dir
from engine.wasm_synth_engine import WasmSynthEngine

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_SHA_WAV_RE = re.compile(r"^/api/audio/([0-9a-f]{64})\.wav$")
_VOICE_LIB_AUDIO_RE = re.compile(r"^/api/voice-library/audio/([A-Za-z0-9_.\-]+)$")
_WASM_MODULE_RE = re.compile(r"^/api/wasm-cartridges/([A-Za-z0-9_.\-]+)/module\.wasm$")


def _voice_library_dir() -> Path:
    for root in default_svs_search_roots():
        vd = root / "voices"
        if vd.is_dir():
            return vd
    return Path(__file__).resolve().parent.parent / "models" / "voices"


def _load_voice_library() -> list[dict[str, Any]]:
    """Return curated local zero-shot artist reference clips from `models/voices/`."""
    vdir = _voice_library_dir()
    out: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    manifest_p = vdir / "manifest.json"
    if manifest_p.is_file():
        try:
            items = json.loads(manifest_p.read_text(encoding="utf-8"))
            if isinstance(items, list):
                for item in items:
                    fn = str(item.get("file", "")).strip()
                    fp = vdir / fn
                    if fn and fp.is_file():
                        seen_files.add(fn)
                        out.append(
                            {
                                "id": str(item.get("id", fp.stem)),
                                "label": str(item.get("label", fp.stem)),
                                "file": fn,
                                "path": str(fp.resolve()),
                                "preview_url": f"/api/voice-library/audio/{fn}",
                                "role": str(item.get("role", "vocal")),
                                "source": str(item.get("source", "local")),
                            }
                        )
        except Exception:
            pass
    if vdir.is_dir():
        for fp in sorted(vdir.iterdir()):
            if fp.is_file() and fp.suffix.lower() in (".flac", ".wav") and fp.name not in seen_files:
                out.append(
                    {
                        "id": fp.stem,
                        "label": fp.stem.replace("_", " ").title(),
                        "file": fp.name,
                        "path": str(fp.resolve()),
                        "preview_url": f"/api/voice-library/audio/{fp.name}",
                        "role": "vocal",
                        "source": "local",
                    }
                )
    return out


def default_channel_fx() -> list[dict[str, Any]]:
    """Standard horizontal FX Rack signal chain (`HPF -> 3-Band EQ -> Comp -> Room`)."""
    return [
        {"type": "hpf", "enabled": True, "freq_hz": 80},
        {"type": "eq3", "enabled": True, "low_db": 0, "mid_db": 0, "high_db": 0},
        {"type": "comp", "enabled": False, "threshold_db": -18, "ratio": 3, "attack_ms": 12, "release_ms": 140},
        {"type": "room", "enabled": False, "wet": 0.18, "decay_sec": 1.4},
    ]


def build_starter_graph() -> ProvenanceGraph:
    """Create a clean, playable starter Provenance DAG (C major evening indie sketch)."""
    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "bpm"}, node_id="bpm", name="Tempo (BPM)", label="Tempo (BPM)")
    key = g.create_node("text", {"value": "C major", "language": "", "role": "key"}, node_id="key", name="Song Key", label="Song Key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)

    g.create_node(
        "phrase",
        {
            "name": "Evening Piano Motif",
            "length_bars": 4,
            "notes": [
                {"start_beat": 0, "dur_beats": 1, "pitch": 67, "velocity": 92},
                {"start_beat": 1, "dur_beats": 1, "pitch": 65, "velocity": 88},
                {"start_beat": 2, "dur_beats": 1, "pitch": 64, "velocity": 90},
                {"start_beat": 3, "dur_beats": 1, "pitch": 67, "velocity": 94},
                {"start_beat": 4, "dur_beats": 1, "pitch": 60, "velocity": 96},
                {"start_beat": 5, "dur_beats": 1, "pitch": 62, "velocity": 90},
                {"start_beat": 6, "dur_beats": 2, "pitch": 64, "velocity": 92},
                {"start_beat": 8, "dur_beats": 1, "pitch": 65, "velocity": 90},
                {"start_beat": 9, "dur_beats": 1, "pitch": 64, "velocity": 88},
                {"start_beat": 10, "dur_beats": 1, "pitch": 62, "velocity": 86},
                {"start_beat": 11, "dur_beats": 1, "pitch": 65, "velocity": 92},
                {"start_beat": 12, "dur_beats": 1, "pitch": 59, "velocity": 88},
                {"start_beat": 13, "dur_beats": 1, "pitch": 60, "velocity": 94},
                {"start_beat": 14, "dur_beats": 2, "pitch": 62, "velocity": 90},
            ],
            "lyrics_text": "",
            "language": "fi",
        },
        node_id="phrase_piano",
        name="Evening Piano Motif",
        label="Evening Piano Motif",
    )
    vocal_lyrics = g.create_node(
        "text",
        {"value": "[Chorus]\nHiljainen huone, ilta kuulee", "language": "fi", "role": "lyrics"},
        name="",
        label="Vocal Lyrics",
    )
    g.create_node(
        "phrase",
        {
            "name": "Hiljainen Huone (Vocal)",
            "length_bars": 4,
            "notes": [
                {"start_beat": 0, "dur_beats": 1, "pitch": 67, "velocity": 96, "syllable": "Hil"},
                {"start_beat": 1, "dur_beats": 1, "pitch": 65, "velocity": 94, "syllable": "jai"},
                {"start_beat": 2, "dur_beats": 2, "pitch": 64, "velocity": 96, "syllable": "nen"},
                {"start_beat": 4, "dur_beats": 2, "pitch": 60, "velocity": 98, "syllable": "huo"},
                {"start_beat": 6, "dur_beats": 2, "pitch": 62, "velocity": 92, "syllable": "ne"},
                {"start_beat": 8, "dur_beats": 1, "pitch": 65, "velocity": 94, "syllable": "il"},
                {"start_beat": 9, "dur_beats": 1, "pitch": 64, "velocity": 92, "syllable": "ta"},
                {"start_beat": 10, "dur_beats": 2, "pitch": 62, "velocity": 94, "syllable": "kuu"},
                {"start_beat": 12, "dur_beats": 2, "pitch": 60, "velocity": 96, "syllable": "le"},
                {"start_beat": 14, "dur_beats": 2, "pitch": 64, "velocity": 92, "syllable": "e"},
            ],
            "lyrics_text": "",
            "lyrics_node_id": vocal_lyrics.id,
            "language": "fi",
        },
        node_id="phrase_vocal",
        name="Hiljainen Huone (Vocal)",
        label="Hiljainen Huone (Vocal)",
    )
    cap_piano = g.create_node(
        "text",
        {
            "value": "solo acoustic grand piano, rich natural piano tone, clean studio recording, single instrument only",
            "language": "en",
            "role": "caption",
        },
        name="",
        label="Acoustic Piano Caption",
    )
    g.create_node(
        "voice",
        {
            "name": "Grand Piano (Stem Synth)",
            "role": "instrument",
            "caption": "",
            "caption_node_id": cap_piano.id,
            "engine_id": "stem_synth",
            "model_ref": DEFAULT_STEM_MODEL_REF,
            "default_params": {"instrument": "piano"},
        },
        node_id="voice_piano",
        name="Grand Piano (Stem Synth)",
        label="Grand Piano (Stem Synth)",
    )
    cap_vocal = g.create_node(
        "text",
        {"value": "clear wistful Finnish female indie vocal, intimate close mic, dry studio", "language": "en", "role": "caption"},
        name="",
        label="Finnish Vocal Caption",
    )
    g.create_node(
        "voice",
        {
            "name": "Finnish Vocal (SVS 2.0)",
            "role": "vocal",
            "caption": "",
            "caption_node_id": cap_vocal.id,
            "engine_id": "finnish_svs",
            "model_ref": "finnish_svs_v2",
            "default_params": {},
        },
        node_id="voice_vocal",
        name="Finnish Vocal (SVS 2.0)",
        label="Finnish Vocal (SVS 2.0)",
    )

    g.create_node(
        "track",
        {
            "name": "Main Arrangement",
            "length_bars": 8,
            "lanes": [
                {"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"},
                {"lane_id": "lane_vocal", "label": "Lead Vocal", "default_channel": "lead_vocal"},
                {"lane_id": "lane_auto", "label": "Automation", "default_channel": "master"},
            ],
            "clips": [],
            "automations": [],
        },
        node_id="track_song",
        name="Main Arrangement",
        label="Track: Main Arrangement",
        metadata={"active": True},
    )
    g.create_node(
        "track",
        {
            "name": "Piano Track",
            "length_bars": 8,
            "lanes": [{"lane_id": "lane_piano", "label": "Piano", "default_channel": "piano"}],
            "clips": [],
            "automations": [],
        },
        node_id="track_piano",
        name="Piano Track",
        label="Track: Piano",
    )
    g.create_node(
        "track",
        {
            "name": "Lead Vocal Track",
            "length_bars": 8,
            "lanes": [{"lane_id": "lane_vocal", "label": "Lead Vocal", "default_channel": "lead_vocal"}],
            "clips": [],
            "automations": [],
        },
        node_id="track_vocal",
        name="Lead Vocal Track",
        label="Track: Lead Vocal",
    )

    # Shared Room Send channel (named!) + private unnamed parameter & FX nodes for Piano & Vocal
    fx_room = g.create_node(
        "fx_chain",
        {"modules": FX_ROLE_PRESETS["studio_room_send"], "preset": "studio_room_send"},
        name="Studio Room FX",
        label="Studio Room FX",
    )
    room_gain = g.create_node("decimal", {"value": Decimal("-2"), "unit": "dB"}, name="")
    room_pan = g.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
    ch_room = g.create_node(
        "mix_channel",
        {
            "name": "Studio Room",
            "channel_key": "studio_room",
            "gain_node_id": room_gain.id,
            "pan_node_id": room_pan.id,
            "fx_chain_node_id": fx_room.id,
            "sends": [],
        },
        node_id="ch_room",
        name="Studio Room (Send)",
        label="Studio Room",
    )

    p_gain = g.create_node("decimal", {"value": Decimal("-1.5"), "unit": "dB"}, name="")
    p_pan = g.create_node("decimal", {"value": Decimal("-0.15"), "unit": "pan"}, name="")
    p_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["warm_piano"], "preset": "warm_piano"}, name="")
    p_send = g.create_node("decimal", {"value": Decimal("0.15"), "unit": "send"}, name="")
    ch_piano = g.create_node(
        "mix_channel",
        {
            "name": "Piano",
            "channel_key": "piano",
            "gain_db": Decimal("-1.5"),
            "pan": Decimal("-0.15"),
            "gain_node_id": p_gain.id,
            "pan_node_id": p_pan.id,
            "fx_chain_node_id": p_fx.id,
            "sends": [{"send_id": "s_room", "target_channel_id": ch_room.id, "level_node_id": p_send.id}],
            "placements": [],
        },
        node_id="ch_piano",
        name="Mix: Piano",
        label="Mix: Piano",
    )

    v_gain = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    v_pan = g.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
    v_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["finnish_vocal"], "preset": "finnish_vocal"}, name="Suomen Laulu FX", label="Suomen Laulu FX")
    v_send = g.create_node("decimal", {"value": Decimal("0.22"), "unit": "send"}, name="")
    ch_vocal = g.create_node(
        "mix_channel",
        {
            "name": "Lead Vocal",
            "channel_key": "lead_vocal",
            "gain_db": Decimal("0"),
            "pan": Decimal("0"),
            "gain_node_id": v_gain.id,
            "pan_node_id": v_pan.id,
            "fx_chain_node_id": v_fx.id,
            "sends": [{"send_id": "s_room", "target_channel_id": ch_room.id, "level_node_id": v_send.id}],
            "placements": [],
        },
        node_id="ch_vocal",
        name="Mix: Lead Vocal",
        label="Mix: Lead Vocal",
    )

    m_gain = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    m_lufs = g.create_node("decimal", {"value": Decimal("-14"), "unit": "LUFS"}, name="")
    m_fx = g.create_node("fx_chain", {"modules": FX_ROLE_PRESETS["master"], "preset": "master"}, name="Master Bus FX", label="Master Bus FX")
    master = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [ch_piano.id, ch_vocal.id, ch_room.id],
            "gain_node_id": m_gain.id,
            "target_lufs_node_id": m_lufs.id,
            "fx_chain_node_id": m_fx.id,
            "sends": [],
        },
        node_id="mix_master",
        name="Master Mix",
        label="Master Mix",
    )
    g.bind_tag("project.master", master.id)
    # Clear starter undo history so first user action is clean
    g._undo_stack.clear()
    g._redo_stack.clear()
    return g


from .server_commands import StudioCommandsMixin


class StudioApp(StudioCommandsMixin):
    """Thread-safe controller backing the Super Studio HTTP API and auto-saving to disk."""

    def __init__(
        self,
        project_dir: Path | str,
        *,
        engines: Mapping[str, AudioEngine] | None = None,
        clean_starter: bool = False,
    ) -> None:
        self.project_dir = Path(project_dir).expanduser().resolve()
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.graph_path = self.project_dir / "studio.json"
        self.blob_store = AudioBlobStore(self.project_dir / "audio")

        # Prioritize project-local bundled WASM synth & FX cartridges (`SPEC-042` / `WRK-034`)
        set_project_wasm_search_root(self.project_dir / "wasm")
        set_project_wasm_fx_search_dir(self.project_dir / "wasm_fx")

        eng_map: dict[str, AudioEngine] = {
            "guide_synth": GuideSynthEngine(),
            "acestep": AceStepEngine(),
            "finnish_svs": FinnishSVSEngine(),
            "stem_synth": StemSynthEngine(),
            "wasm_synth": WasmSynthEngine(search_roots=default_wasm_search_roots()),
            "sampler": SamplerEngine(),
        }
        if engines:
            eng_map.update(engines)
        self.runner = StudioRunner(self.blob_store, engines=eng_map)
        self._lock = threading.RLock()
        self._save_gen: int = 0
        self._last_disk_stat: tuple[int, int, int] | None = None
        self._last_disk_sha: str = ""

        if self.graph_path.is_file():
            self.graph = ProvenanceGraph.load_json(self.graph_path)
            self._record_disk_signature()
        else:
            self.graph = build_clean_starter_graph() if clean_starter else build_starter_graph()
            self._save()
        record_recent_project(self.project_dir)

    @staticmethod
    def _stat_sig(path: Path) -> tuple[int, int, int] | None:
        try:
            st = path.stat()
            return (int(st.st_mtime_ns), int(st.st_size), int(st.st_ino))
        except OSError:
            return None

    def _record_disk_signature(self) -> None:
        st = self._stat_sig(self.graph_path)
        sha = ""
        if st is not None:
            try:
                sha = hashlib.sha256(self.graph_path.read_bytes()).hexdigest()
            except OSError:
                sha = ""
        self._last_disk_stat = st
        self._last_disk_sha = sha

    def _save(self) -> None:
        if getattr(self, "_suspend_save", False):
            return
        self.graph.save_json(self.graph_path)
        self._save_gen += 1
        self._record_disk_signature()

    def command_audit_project(self) -> dict[str, Any]:
        """Run a read-only portability & format audit on the active project (`SPEC-042`)."""
        with self._lock:
            return audit_project(self.project_dir, self.graph).to_dict()

    def command_set_project_text(
        self,
        tag: str,
        value: str,
        *,
        role: str,
        default_name: str,
        language: str = "fi",
    ) -> dict[str, Any]:
        """Create or update a canonical project metadata `text` node (e.g. `#project.title`, `#project.notes`)."""
        with self._lock:
            try:
                node = self.graph.resolve_tag(tag)
            except KeyError:
                node = None
            text_val = str(value)
            if node is not None and node.kind == "text" and node.is_editable:
                if node.as_text() == text_val:
                    return {"node": node.to_dict(), "tag": tag, "changed": False}
                p = node.payload_copy()
                p["value"] = text_val
                if not p.get("role"):
                    p["role"] = role
                updated = self.graph.update_node(node.id, p)
                self._save()
                return {"node": updated.to_dict(), "tag": tag, "changed": True}
            created = self.graph.create_node(
                "text",
                {"value": text_val, "language": language, "role": role},
                name=default_name,
                label=default_name,
            )
            self.graph.bind_tag(tag, created.id)
            self._save()
            return {"node": created.to_dict(), "tag": tag, "changed": True}

    def command_bundle_project(
        self,
        *,
        export_zip: bool = False,
        zip_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Freeze external reference audio clips & used WASM synth/FX cartridges into this project (`SPEC-042`)."""
        with self._lock:
            res = bundle_project(
                self.project_dir,
                self.graph,
                export_zip=export_zip,
                zip_path=zip_path,
            )
            self._save_gen += 1
            self._record_disk_signature()
            return res.to_dict()

    def list_available_projects(
        self,
        *,
        projects_root: Path | str | None = None,
        recent_file: Path | str | None = None,
    ) -> list[dict[str, Any]]:
        """List discovered & recent Super Studio projects (`SPEC-044`)."""
        with self._lock:
            return list_projects(
                projects_root=projects_root,
                current_dir=self.project_dir,
                recent_file=recent_file,
            )

    def switch_project(
        self,
        target: Path | str,
        *,
        create_new: bool = False,
        title: str = "",
        bpm: float | Decimal | None = None,
        key: str = "",
        projects_root: Path | str | None = None,
        recent_file: Path | str | None = None,
    ) -> dict[str, Any]:
        """Fail-closed zero-restart hot-swap into an existing or newly created Super Studio project (`SPEC-044`)."""
        with self._lock:
            if create_new:
                new_dir, inferred_title = resolve_new_project_dir(str(target), projects_root=projects_root)
                new_graph = build_clean_starter_graph()
                eff_title = str(title or inferred_title).strip()
                if eff_title:
                    t_node = new_graph.create_node(
                        "text",
                        {"value": eff_title, "language": "fi", "role": "project_title"},
                        name="Song Title",
                        label="Song Title",
                    )
                    new_graph.bind_tag("project.title", t_node.id)
                if bpm is not None:
                    b_val = Decimal(str(bpm))
                    if b_val <= 0 or b_val > Decimal("400"):
                        raise ValueError(f"BPM must be in (0, 400], got {bpm}")
                    b_node = new_graph.get_tag_node("project.bpm")
                    if b_node is not None:
                        bp = b_node.payload_copy()
                        bp["value"] = b_val
                        new_graph.update_node(b_node.id, bp)
                if key and str(key).strip():
                    k_node = new_graph.get_tag_node("project.key")
                    if k_node is not None:
                        kp = k_node.payload_copy()
                        kp["value"] = str(key).strip()
                        new_graph.update_node(k_node.id, kp)
                new_graph._undo_stack.clear()
                new_graph._redo_stack.clear()
                new_dir.mkdir(parents=True, exist_ok=True)
                new_gpath = new_dir / "studio.json"
                new_graph.save_json(new_gpath)
            else:
                new_dir = resolve_open_project_dir(str(target), projects_root=projects_root)
                new_gpath = new_dir / "studio.json"
                # Load & validate completely BEFORE mutating active controller state (fail-closed!)
                new_graph = ProvenanceGraph.load_json(new_gpath)

            self.project_dir = new_dir
            self.graph_path = new_gpath
            self.blob_store = AudioBlobStore(self.project_dir / "audio")
            self.runner.blob_store = self.blob_store
            self.graph = new_graph

            # Update project-local WASM synth & FX search roots immediately!
            set_project_wasm_search_root(self.project_dir / "wasm")
            set_project_wasm_fx_search_dir(self.project_dir / "wasm_fx")
            try:
                wasm_eng = self.runner.get_engine("wasm_synth")
            except KeyError:
                wasm_eng = None
            if wasm_eng is not None and hasattr(wasm_eng, "search_roots"):
                try:
                    wasm_eng.search_roots = list(default_wasm_search_roots())
                except Exception:
                    pass

            self._save_gen += 1
            self._record_disk_signature()
            record_recent_project(self.project_dir, recent_file=recent_file)

            t_n = self.graph.get_tag_node("project.title")
            t_str = t_n.as_text().strip() if (t_n is not None and t_n.kind == "text") else ""
            return {
                "project_dir": str(self.project_dir),
                "dir_name": self.project_dir.name,
                "title": t_str,
                "created": bool(create_new),
                "node_count": len(self.graph.nodes()),
            }

    def rename_project(
        self,
        new_name: str,
        *,
        title: str = "",
        recent_file: Path | str | None = None,
    ) -> dict[str, Any]:
        """Atomically rename the active project folder and `#project.title` (fail-closed, `SPEC-058`)."""
        with self._lock:
            old_dir = self.project_dir.resolve()
            target_dir, inferred_title = resolve_rename_project_dir(old_dir, new_name)
            eff_title = str(title or inferred_title).strip()

            # Update or create `#project.title` node before moving folder
            t_node = self.graph.get_tag_node("project.title")
            if t_node is not None and t_node.kind == "text" and t_node.is_editable:
                tp = t_node.payload_copy()
                tp["value"] = eff_title
                self.graph.update_node(t_node.id, tp)
            else:
                tn = self.graph.create_node(
                    "text",
                    {"value": eff_title, "language": "fi", "role": "project_title"},
                    name="Song Title",
                    label="Song Title",
                )
                self.graph.bind_tag("project.title", tn.id)
            self.graph.save_json(self.graph_path)

            moved = target_dir != old_dir
            if moved:
                old_dir.rename(target_dir)
                self.project_dir = target_dir
                self.graph_path = target_dir / "studio.json"
                self.blob_store = AudioBlobStore(self.project_dir / "audio")
                self.runner.blob_store = self.blob_store
                set_project_wasm_search_root(self.project_dir / "wasm")
                set_project_wasm_fx_search_dir(self.project_dir / "wasm_fx")
                try:
                    wasm_eng = self.runner.get_engine("wasm_synth")
                except KeyError:
                    wasm_eng = None
                if wasm_eng is not None and hasattr(wasm_eng, "search_roots"):
                    try:
                        wasm_eng.search_roots = list(default_wasm_search_roots())
                    except Exception:
                        pass

            self._save_gen += 1
            self._record_disk_signature()
            replace_recent_project(old_dir, self.project_dir, recent_file=recent_file)
            return {
                "old_dir": str(old_dir),
                "project_dir": str(self.project_dir),
                "dir_name": self.project_dir.name,
                "title": eff_title,
                "moved": moved,
            }

    def command_export_project(
        self,
        *,
        mode: str = "wav",
        track_id: str | None = None,
        mixer_id: str | None = None,
        path: str | Path | None = None,
        sample_rate: int = 48000,
    ) -> dict[str, Any]:
        """Export active project as `wav`, `mp3` (320k), `stems`, or self-contained `zip` (`SPEC-044`)."""
        with self._lock:
            res = export_project_outputs(
                self.project_dir,
                self.graph,
                self.runner,
                mode=mode,
                track_id=track_id,
                mixer_id=mixer_id,
                out_path=path,
                sample_rate=sample_rate,
            )
            if str(mode).strip().lower() == "zip":
                self._save_gen += 1
                self._record_disk_signature()
            return res

    def disk_has_external_change(self) -> bool:
        """Fast `O(1)` lock-free `stat()` check for external `studio.json` edits (`SPEC-030`)."""
        st = self._stat_sig(self.graph_path)
        return st is not None and st != self._last_disk_stat

    def sync_from_disk_if_changed(self, *, force: bool = False) -> ExternalSyncDiff | None:
        """Reload `studio.json` if modified externally (off-lock parse + local-save race guard).

        Returns `ExternalSyncDiff` when the in-memory graph actually changed, or `None` when
        unchanged, partially written/invalid JSON, or superseded by a concurrent local `_save()`.
        """
        with self._lock:
            expected_gen = self._save_gen
            last_stat = self._last_disk_stat
            last_sha = self._last_disk_sha
            registry = self.graph.registry

        st = self._stat_sig(self.graph_path)
        if st is None:
            return None
        if not force and st == last_stat:
            return None

        try:
            raw_bytes = self.graph_path.read_bytes()
        except OSError:
            return None
        sha = hashlib.sha256(raw_bytes).hexdigest()
        if not force and sha == last_sha:
            with self._lock:
                if self._save_gen == expected_gen:
                    self._last_disk_stat = st
            return None

        try:
            raw_obj = json.loads(raw_bytes.decode("utf-8"))
            incoming = ProvenanceGraph.from_dict(raw_obj, registry=registry)
        except Exception:
            # Partial / mid-write JSON on disk: leave `_last_disk_stat` untouched to retry next tick.
            return None

        with self._lock:
            if self._save_gen != expected_gen:
                # Local edit saved while we were parsing an older disk snapshot — never clobber it.
                return None
            diff = self.graph.apply_external_snapshot(incoming, record_undo=True)
            self._last_disk_stat = st
            self._last_disk_sha = sha
            return diff if diff.has_changes else None

    def _serialize_node(self, node: Node, *, in_use_ids: set[str] | None = None) -> dict[str, Any]:
        d = node.to_dict()
        d["is_named"] = node.is_named
        d["is_derived"] = node.is_derived
        d["is_immutable"] = node.is_immutable
        d["is_editable"] = node.is_editable
        d["is_thawed"] = node.is_thawed
        d["is_stale"] = self.graph.is_stale(node.id)
        d["is_in_use"] = (node.id in in_use_ids) if in_use_ids is not None else False
        d["thaw_source_changed"] = self.graph.is_thaw_source_changed(node.id)
        d["tags"] = list(self.graph.tags_for_node(node.id))
        d["owner_ids"] = list(self.graph.owner_ids(node.id))
        d["upstream"] = list(self.graph.upstream(node.id, recursive=False))
        d["downstream"] = list(self.graph.downstream(node.id, recursive=False))
        if node.kind == "realization":
            sha = str(node.payload.get("audio_sha256", ""))
            d["audio_url"] = f"/api/audio/{sha}.wav" if self.blob_store.has(sha) else None
        return d

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            adapters = {
                name: {
                    "role": ad.spec.role,
                    "base_model": ad.spec.base_model,
                    "has_lyric_encoder_lora": ad.has_lyric_encoder_lora,
                    "recommended_params": ad.spec.recommended_params,
                }
                for name, ad in list_available_adapters().items()
            }
            all_nodes = self.graph.nodes()
            in_use_ids = self.runner.compute_in_use_ids(self.graph)
            stale_all = list(self.graph.stale_nodes())
            active_stale = [nid for nid in stale_all if nid in in_use_ids]
            unused_takes = self.runner.find_unused_take_ids(self.graph, in_use_ids=in_use_ids)
            named_count = sum(1 for n in all_nodes if n.is_named)
            track_routing: dict[str, dict[str, int]] = {}
            for tr in self.graph.nodes(kind="track"):
                counts: dict[str, int] = {}
                try:
                    flat_clips, _flat_autos = self.runner.flatten_track(self.graph, tr.id)
                    for ev in flat_clips:
                        ck = str(ev["channel"])
                        counts[ck] = counts.get(ck, 0) + 1
                except Exception:
                    pass
                track_routing[tr.id] = counts

            board_channels: dict[str, list[str]] = {}
            for bd in self.graph.nodes(kind="mix_board"):
                keys: set[str] = set()
                stack = list(bd.payload.get("channel_ids") or ())
                seen_ids: set[str] = set()
                while stack:
                    cid = str(stack.pop())
                    if cid in seen_ids or cid not in self.graph:
                        continue
                    seen_ids.add(cid)
                    cn = self.graph.get(cid)
                    if cn.kind == "mix_channel":
                        ck = str(cn.payload.get("channel_key") or "").strip().lower()
                        if ck:
                            keys.add(ck)
                    elif cn.kind == "mix_board":
                        stack.extend(cn.payload.get("channel_ids") or ())
                board_channels[bd.id] = sorted(keys)

            return {
                "project_dir": str(self.project_dir),
                "can_undo": self.graph.can_undo,
                "can_redo": self.graph.can_redo,
                "tags": self.graph.list_tags(),
                "stale_nodes": stale_all,
                "active_stale_nodes": active_stale,
                "unused_takes": unused_takes,
                "kinds": list(self.graph.registry.list_kinds()),
                "engines": sorted(self.runner._engines.keys()),
                "adapters": adapters,
                "voice_library": _load_voice_library(),
                "stem_instruments": list(STEM_INSTRUMENTS),
                "wasm_cartridges": [c.to_summary_dict() for c in discover_cartridges()],
                "fx_presets": FX_ROLE_PRESETS,
                "track_routing": track_routing,
                "board_channels": board_channels,
                "named_count": named_count,
                "unnamed_count": len(all_nodes) - named_count,
                "nodes": [self._serialize_node(n, in_use_ids=in_use_ids) for n in all_nodes],
            }

    def create_node(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            node = self.graph.create_node(
                str(body["kind"]),
                body["payload"],
                node_id=body.get("node_id"),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
                metadata=body.get("metadata"),
            )
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def rename_node(self, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            node = self.graph.rename_node(node_id, str(body.get("name", "")))
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def update_node(self, node_id: str, body: Mapping[str, Any], *, include_state: bool = True) -> dict[str, Any]:
        with self._lock:
            existing = self.graph.get(node_id)
            payload = body["payload"]
            # BUG-005 guard: prevent absurd BPM values like 10 BPM (which create 96s+ renders)
            bpm_tag_node = self.graph.get_tag_node("project.bpm")
            is_bpm_node = (bpm_tag_node is not None and bpm_tag_node.id == node_id) or (
                existing.kind == "decimal" and isinstance(payload, Mapping) and str(payload.get("unit", "")).lower() == "bpm"
            )
            if is_bpm_node and existing.kind == "decimal":
                raw_val = payload["value"] if isinstance(payload, Mapping) and "value" in payload else payload
                val_dec = Decimal(str(raw_val))
                if not (Decimal("30") <= val_dec <= Decimal("260")):
                    raise ValueError(f"BPM must be between 30 and 260 (got {val_dec})")
            node = self.graph.update_node(
                node_id,
                payload,
                label=body.get("label"),
            )
            self._save()
            return {"node": self._serialize_node(node), **({"state": self.get_state()} if include_state else {})}

    def update_metadata(self, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            existing = self.graph.get(node_id)
            merged = dict(existing.metadata)
            patch = body.get("metadata") if "metadata" in body else body
            for k, v in patch.items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            node = self.graph.set_metadata(node_id, merged)
            self._save()
            return {"node": self._serialize_node(node)}

    def thaw_node(self, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            node = self.graph.thaw(node_id, new_node_id=body.get("new_node_id"), label=body.get("label"))
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def delete_node(self, node_id: str, *, cascade: bool = False) -> dict[str, Any]:
        with self._lock:
            if node_id in self.graph and self.graph.get(node_id).kind == "mix_channel":
                return self.command_delete_channel({"channel_id": node_id})
            deleted = self.graph.delete_node(node_id, cascade=cascade)
            self._save()
            return {"deleted_ids": list(deleted), "state": self.get_state()}

    def recompute_node(self, node_id: str) -> dict[str, Any]:
        with self._lock:
            rep = self.runner.recompute_node(self.graph, node_id)
            if rep.refreshed_ids:
                self._save()
            return {
                "node": self._serialize_node(self.graph.get(node_id)),
                "refreshed_ids": list(rep.refreshed_ids),
                "warnings": list(rep.warnings),
                "state": self.get_state(),
            }

    def recompute_all_stale(self, body: Mapping[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            active_only = bool((body or {}).get("active_only", False))
            rep = self.runner.recompute_all_stale(self.graph, active_only=active_only)
            if rep.refreshed_ids:
                self._save()
            return {
                "refreshed_ids": list(rep.refreshed_ids),
                "warnings": list(rep.warnings),
                "state": self.get_state(),
            }

    def prune_unused_takes(self) -> dict[str, Any]:
        """Delete all unnamed, unreferenced derived `realization` takes not reachable from active/track roots."""
        with self._lock:
            candidates = self.runner.find_unused_take_ids(self.graph)
            pruned: list[str] = []
            # Delete downstream-first so leaves go cleanly; never delete any node with live owners or dependents (`BUG-072`)
            for nid in reversed(self.graph.topological_order(candidates)):
                if (
                    nid in self.graph
                    and not self.graph.downstream(nid, recursive=False)
                    and not self.graph.owner_ids(nid)
                ):
                    self.graph.delete_node(nid)
                    pruned.append(nid)
            if pruned:
                self._save()
            return {"pruned_ids": pruned, "state": self.get_state()}

    def detach_thaw(self, node_id: str) -> dict[str, Any]:
        with self._lock:
            node = self.graph.detach_thaw_origin(node_id)
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def replace_node(self, old_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            new_id = str(body["new_id"])
            delete_old = bool(body.get("delete_old", False))
            exclude_ids = tuple(str(x) for x in (body.get("exclude_ids") or ()))
            node = self.graph.replace_node(old_id, new_id, delete_old=delete_old, exclude_ids=exclude_ids)
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def splice_node(self, old_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            new_id = str(body["new_id"])
            node, rewired = self.graph.splice_derived_node(old_id, new_id)
            cascaded: tuple[str, ...] = ()
            if rewired > 0 and node.kind == "phrase":
                cascaded = self.runner.cascade_stale_procedural_phrases(self.graph, new_id)
            self._save()
            return {
                "node": self._serialize_node(node),
                "rewired_count": int(rewired),
                "cascaded_ids": list(cascaded),
                "state": self.get_state(),
            }

    def command_derive_decimal(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            node = self.runner.derive_decimal_transform(
                self.graph,
                str(body["input_id"]),
                op=str(body.get("op", "scale")),
                factor=body.get("factor"),
                delta=body.get("delta"),
                replace_id=str(body["replace_id"]) if body.get("replace_id") else None,
                delete_old=bool(body.get("delete_old", False)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def command_transpose_phrase(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            node = self.runner.derive_phrase_transpose(
                self.graph,
                str(body["phrase_id"]),
                semitones=int(body["semitones"]),
                replace_id=str(body["replace_id"]) if body.get("replace_id") else None,
                delete_old=bool(body.get("delete_old", False)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def command_rekey_phrase(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            if bool(body.get("in_place", False)):
                node = self.runner.rekey_phrase_in_place(
                    self.graph,
                    str(body["phrase_id"]),
                    from_key=str(body["from_key"]),
                    to_key=str(body["to_key"]),
                    octave_shift=int(body.get("octave_shift", 0) or 0),
                    accidental_mode=str(body.get("accidental_mode") or "preserve"),
                )
            else:
                node = self.runner.derive_phrase_rekey(
                    self.graph,
                    str(body["phrase_id"]),
                    from_key=str(body["from_key"]),
                    to_key=str(body["to_key"]),
                    octave_shift=int(body.get("octave_shift", 0) or 0),
                    accidental_mode=str(body.get("accidental_mode") or "preserve"),
                    replace_id=str(body["replace_id"]) if body.get("replace_id") else None,
                    delete_old=bool(body.get("delete_old", False)),
                    name=str(body.get("name", "")),
                    label=str(body.get("label", "")),
                )
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def command_procedural_phrase(self, op: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """Execute any composable procedural phrase derivation (`SPEC-020` / `WRK-016`) and persist."""
        with self._lock:
            r = self.runner
            g = self.graph
            name = str(body.get("name", ""))
            label = str(body.get("label", ""))
            rep = str(body["replace_id"]) if body.get("replace_id") else None
            del_old = bool(body.get("delete_old", False))

            if op == "chords":
                raw_b = body.get("bars")
                bars_arg: float | str = (
                    "auto"
                    if raw_b is None or (isinstance(raw_b, str) and raw_b.strip().lower() in ("", "auto", "none"))
                    else float(raw_b)
                )
                node = r.derive_phrase_chords(
                    g,
                    progression=str(body["progression"]) if body.get("progression") is not None else None,
                    progression_node_id=str(body["progression_node_id"]) if body.get("progression_node_id") else None,
                    key_node_id=str(body["key_node_id"]) if body.get("key_node_id") else None,
                    bars=bars_arg,
                    octave=int(body.get("octave", 3)),
                    voicing=str(body.get("voicing", "close")),
                    velocity=int(body.get("velocity", 84)),
                    gate=float(body.get("gate", 0.95)),
                    time_sig=str(body.get("time_sig") or "4/4"),
                    key_override=str(body["key_override"]) if body.get("key_override") else None,
                    name=name,
                    label=label,
                )
            elif op == "euclidean":
                node = r.derive_phrase_euclidean(
                    g,
                    k=int(body.get("k", 5)),
                    n=int(body.get("n", 8)),
                    rotation=int(body.get("rotation", 0)),
                    k_node_id=str(body["k_node_id"]) if body.get("k_node_id") else None,
                    n_node_id=str(body["n_node_id"]) if body.get("n_node_id") else None,
                    rot_node_id=str(body["rot_node_id"]) if body.get("rot_node_id") else None,
                    step_beats=float(body.get("step_beats", 0.25)),
                    bars=float(body.get("bars", 4.0)),
                    pitch=int(body.get("pitch", 60)),
                    velocity=int(body.get("velocity", 92)),
                    accent_velocity=int(body.get("accent_velocity", 116)),
                    accent_every=int(body.get("accent_every", 4)),
                    swing=float(body.get("swing", 0.0)),
                    gate=float(body.get("gate", 0.8)),
                    time_sig=str(body.get("time_sig") or "4/4"),
                    name=name,
                    label=label,
                )
            elif op == "arpeggiate":
                node = r.derive_phrase_arpeggiate(
                    g,
                    str(body["phrase_id"]),
                    pattern=str(body.get("pattern", "up")),
                    rate_beats=float(body.get("rate_beats", 0.25)),
                    octaves=int(body.get("octaves", 1)),
                    gate=float(body.get("gate", 0.85)),
                    seed=int(body.get("seed", 42)),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "apply_rhythm":
                node = r.derive_phrase_apply_rhythm(
                    g,
                    str(body["harmony_id"]),
                    str(body["rhythm_id"]),
                    mode=str(body.get("mode", "chord")),
                    octaves=int(body.get("octaves", 1)),
                    gate=float(body.get("gate", 0.9)),
                    seed=int(body.get("seed", 42)),
                    name=name,
                    label=label,
                )
            elif op == "merge":
                node = r.derive_phrase_merge(
                    g,
                    [str(x) for x in (body.get("phrase_ids") or ())],
                    bars=float(body["bars"]) if body.get("bars") is not None else None,
                    dedupe=bool(body.get("dedupe", True)),
                    name=name,
                    label=label,
                )
            elif op == "concat":
                node = r.derive_phrase_concat(
                    g,
                    [str(x) for x in (body.get("phrase_ids") or ())],
                    name=name,
                    label=label,
                )
            elif op == "harmonize":
                node = r.derive_phrase_harmonize(
                    g,
                    str(body["phrase_id"]),
                    degree=int(body.get("degree", 3)),
                    key_node_id=str(body["key_node_id"]) if body.get("key_node_id") else None,
                    include_source=bool(body.get("include_source", False)),
                    velocity_scale=float(body.get("velocity_scale", 0.88)),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "humanize":
                node = r.derive_phrase_humanize(
                    g,
                    str(body["phrase_id"]),
                    timing_beats=float(body.get("timing_beats", 0.02)),
                    vel_jitter=int(body.get("vel_jitter", 10)),
                    seed=int(body.get("seed", 42)),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "repeat":
                node = r.derive_phrase_repeat(
                    g,
                    str(body["phrase_id"]),
                    times=int(body.get("times", 2)),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "slice":
                eb = body.get("end_bar")
                node = r.derive_phrase_slice(
                    g,
                    str(body["phrase_id"]),
                    start_bar=float(body.get("start_bar", 0.0)),
                    end_bar=float(eb) if eb is not None else None,
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "invert":
                ap = body.get("axis_pitch")
                node = r.derive_phrase_invert(
                    g,
                    str(body["phrase_id"]),
                    axis_pitch=int(ap) if ap is not None else None,
                    key_node_id=str(body["key_node_id"]) if body.get("key_node_id") else None,
                    diatonic=bool(body.get("diatonic", True)),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "retrograde":
                node = r.derive_phrase_retrograde(
                    g,
                    str(body["phrase_id"]),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "scale_time":
                node = r.derive_phrase_scale_time(
                    g,
                    str(body["phrase_id"]),
                    factor=float(body.get("factor", 0.5)),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "voicing":
                node = r.derive_phrase_voicing(
                    g,
                    str(body["phrase_id"]),
                    shape=str(body.get("shape", "open")),
                    octaves=body.get("octaves", [0]),
                    bass_oct=int(body.get("bass_oct", 0) or 0),
                    top_oct=int(body.get("top_oct", 0) or 0),
                    replace_id=rep,
                    delete_old=del_old,
                    name=name,
                    label=label,
                )
            elif op == "arrange":
                node = r.derive_phrase_arrange(
                    g,
                    blocks=list(body.get("blocks") or ()),
                    key_node_id=str(body["key_node_id"]) if body.get("key_node_id") else None,
                    length_bars=float(body.get("length_bars", 8.0)),
                    time_sig=str(body.get("time_sig", "4/4")),
                    name=name,
                    label=label,
                )
            else:
                raise ValueError(f"Unknown procedural phrase op `{op}`")
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def command_update_procedural_phrase(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Update a derived `phrase.*` node's params/inputs in place and cascade downstream CPU phrases (`SPEC-034`)."""
        with self._lock:
            nid = str(body["node_id"])
            params = dict(body["params"]) if isinstance(body.get("params"), Mapping) else None
            inputs = dict(body["inputs"]) if isinstance(body.get("inputs"), Mapping) else None
            node, cascaded = self.runner.update_procedural_phrase(
                self.graph, nid, params=params, inputs=inputs
            )
            self._save()
            return {
                "node": self._serialize_node(node),
                "cascaded_ids": list(cascaded),
                "state": self.get_state(),
            }

    def command_design_voice(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Synthesize/sculpt/morph a dry 48 kHz voice reference and bind it to `voice_id` (`WRK-024`)."""
        with self._lock:
            vid = str(body["voice_id"]) if body.get("voice_id") else None
            spec = dict(body.get("spec") or {})
            exec_res = self.runner.synthesize_voice_reference(
                self.graph,
                voice_id=vid,
                spec=spec,
                bind_to_voice=bool(body.get("bind_to_voice", True)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {
                "node": self._serialize_node(exec_res.node),
                "audio_path": str(exec_res.audio_path),
                "cache_hit": exec_res.cache_hit,
                "state": self.get_state(),
            }

    def bind_tag(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            node = self.graph.bind_tag(str(body["tag"]), str(body["node_id"]))
            self._save()
            return {"node": self._serialize_node(node), "state": self.get_state()}

    def unbind_tag(self, tag_name: str) -> dict[str, Any]:
        with self._lock:
            removed = self.graph.unbind_tag(tag_name)
            if removed:
                self._save()
            return {"removed": removed, "state": self.get_state()}

    def undo(self) -> dict[str, Any]:
        with self._lock:
            changed = self.graph.undo()
            if changed:
                self._save()
            return {"changed": changed, "state": self.get_state()}

    def redo(self) -> dict[str, Any]:
        with self._lock:
            changed = self.graph.redo()
            if changed:
                self._save()
            return {"changed": changed, "state": self.get_state()}

    def analyze_finnish(self, body: Mapping[str, Any]) -> dict[str, Any]:
        lyrics = str(body.get("lyrics_text", ""))
        notes = list(body.get("notes") or [])
        report = align_lyrics_to_notes(lyrics, notes)
        return {
            "status": report.status,
            "syllables": syllabify_text(lyrics),
            "ipa": text_to_ipa(lyrics),
            "syllable_count": report.syllable_count,
            "note_count": report.note_count,
            "ratio": report.ratio,
            "pairs": [
                {
                    "note_index": p.note_index,
                    "syllable": p.syllable,
                    "ipa": p.ipa,
                    "is_melisma_extension": p.is_melisma_extension,
                }
                for p in report.pairs
            ],
            "overflow_syllables": list(report.overflow_syllables),
            "warnings": list(report.warnings),
        }

    def command_detect_key(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            phrase_id = str(body["phrase_id"])
            bind_key = bool(body.get("bind_project_key", True))
            derived = self.runner.detect_and_derive_key(self.graph, phrase_id, bind_project_key=bind_key)
            self._save()
            return {
                "key": derived["key"].as_text(),
                "key_node_id": derived["key"].id,
                "in_scale_ratio": str(derived["in_scale_ratio"].as_decimal()),
                "state": self.get_state(),
            }

from .http_server import _error_response, create_http_server, make_handler, run_server  # noqa: E402,F401
