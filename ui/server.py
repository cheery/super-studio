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
from engine.runner import StudioRunner
from engine.stem_engine import DEFAULT_STEM_MODEL_REF, StemSynthEngine
from engine.stem_planner import STEM_INSTRUMENTS, resolve_stem_instrument
from engine.store import AudioBlobStore
from engine.svs_engine import FinnishSVSEngine, default_svs_search_roots
from engine.wasm_cartridge import (
    default_wasm_search_roots,
    discover_cartridges,
    import_sswasm_archive,
    resolve_cartridge,
    set_project_wasm_search_root,
)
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


class StudioApp:
    """Thread-safe controller backing the Super Studio HTTP API and auto-saving to disk."""

    def __init__(
        self,
        project_dir: Path | str,
        *,
        engines: Mapping[str, AudioEngine] | None = None,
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
            self.graph = build_starter_graph()
            self._save()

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
            unused_takes = [
                n.id for n in all_nodes if n.kind == "realization" and n.is_derived and n.id not in in_use_ids and not n.is_named
            ]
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

    def update_node(self, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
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
            return {"node": self._serialize_node(node), "state": self.get_state()}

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
        """Delete all unnamed, unreferenced derived `realization` takes not reachable from active roots."""
        with self._lock:
            in_use = self.runner.compute_in_use_ids(self.graph)
            pruned: list[str] = []
            # Delete downstream-first so leaves go cleanly
            candidates = [
                n.id
                for n in self.graph.nodes(kind="realization")
                if n.is_derived and n.id not in in_use and not n.is_named
            ]
            for nid in reversed(self.graph.topological_order(candidates)):
                if nid in self.graph and not self.graph.downstream(nid, recursive=False):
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

    def resolve_render_anchor(
        self,
        phrase_id: str,
        voice_id: str,
        *,
        seed: int = 42,
        engine_id: str | None = None,
    ) -> Node | None:
        """Ship-anchor lookup: return an existing non-stale `Realization` matching `(phrase, voice, seed)`."""
        with self._lock:
            hit = self.runner.find_anchored_realization(
                self.graph, phrase_id, voice_id, seed=int(seed), engine_id=engine_id
            )
            if hit is not None or engine_id is not None:
                return hit
            # When browsing with default voice engine, also surface an existing `guide_synth` take for the same pair
            return self.runner.find_anchored_realization(
                self.graph, phrase_id, voice_id, seed=int(seed), engine_id="guide_synth"
            )

    def command_render(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            phrase_id = str(body["phrase_id"])
            voice_id = str(body["voice_id"])
            seed_node_id = body.get("seed_node_id")
            if seed_node_id is not None and str(seed_node_id) in self.graph:
                s_existing = self.graph.get(str(seed_node_id))
                seed_val = int(s_existing.as_decimal()) if s_existing.kind == "decimal" else int(body.get("seed", 42))
            else:
                seed_val = int(body.get("seed", 42))
            created_seed_id: str | None = None

            # Ship-anchor fast-path BEFORE allocating any new seed node!
            anchored = self.runner.find_anchored_realization(
                self.graph,
                phrase_id,
                voice_id,
                seed=seed_val,
                engine_id=body.get("engine_id"),
                bpm_node_id=body.get("bpm_node_id"),
                key_node_id=body.get("key_node_id"),
                song_map_id=body.get("song_map_id"),
                lyrics_node_id=body.get("lyrics_node_id"),
                prefix_realization_id=body.get("prefix_realization_id"),
                section_name=str(body.get("section_name", "")),
                params=body.get("params"),
                sample_rate=int(body.get("sample_rate", 48000)),
            )
            if anchored is not None:
                return {
                    "node": self._serialize_node(anchored),
                    "audio_url": f"/api/audio/{anchored.payload['audio_sha256']}.wav",
                    "cache_hit": True,
                    "warnings": [],
                    "state": self.get_state(),
                }

            # BUG-011 fix: each realization gets its OWN private unnamed `Decimal` seed node by default
            # (reusing an existing private seed node for the exact same phrase+voice+seed for cache hits!)
            if seed_node_id is None:
                for n in self.graph.nodes(kind="realization"):
                    if not n.is_derived or n.origin is None or not hasattr(n.origin, "inputs"):
                        continue
                    inps = n.origin.inputs
                    if inps.get("phrase") == (phrase_id,) and inps.get("voice") == (voice_id,) and "seed" in inps:
                        cand_sid = inps["seed"][0]
                        cand_s = self.graph.get(cand_sid)
                        if (
                            cand_s.kind == "decimal"
                            and int(cand_s.as_decimal()) == seed_val
                            and len(self.graph.downstream(cand_sid, recursive=False)) <= 1
                        ):
                            seed_node_id = cand_sid
                            break
                if seed_node_id is None:
                    s_node = self.graph.create_node(
                        "decimal",
                        {"value": Decimal(str(seed_val)), "unit": "seed"},
                        name="",
                        label=f"Seed ({seed_val})",
                    )
                    seed_node_id = s_node.id
                    created_seed_id = s_node.id

            try:
                ex = self.runner.render_realization(
                    self.graph,
                    phrase_id,
                    voice_id,
                    bpm_node_id=body.get("bpm_node_id"),
                    key_node_id=body.get("key_node_id"),
                    song_map_id=body.get("song_map_id"),
                    lyrics_node_id=body.get("lyrics_node_id"),
                    seed_node_id=seed_node_id,
                    prefix_realization_id=body.get("prefix_realization_id"),
                    section_name=str(body.get("section_name", "")),
                    seed=seed_val,
                    params=body.get("params"),
                    engine_id=body.get("engine_id"),
                    sample_rate=int(body.get("sample_rate", 48000)),
                    name=str(body.get("name", "")),
                    label=str(body.get("label", "")),
                )
            except Exception:
                if created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                    self.graph.delete_node(created_seed_id)
                raise
            if ex.cache_hit and created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                self.graph.delete_node(created_seed_id)
            # Optionally auto-assign freshly rendered audio to a mix channel if requested
            channel_id = body.get("assign_channel_id")
            if channel_id and channel_id in self.graph:
                ch = self.graph.get(str(channel_id))
                if ch.kind == "mix_channel" and ch.is_editable:
                    cp = ch.payload_copy()
                    cp["source_node_id"] = ex.node.id
                    cp["placements"] = [{"realization_id": ex.node.id, "start_bar": 0}]
                    self.graph.update_node(ch.id, cp)
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "warnings": list(ex.warnings),
                "state": self.get_state(),
            }

    def prepare_render_placeholder(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Phase 1 for async `render.run`: validate & return cache hit or empty `pending=True` placeholder (`SPEC-023`)."""
        with self._lock:
            phrase_id = str(body["phrase_id"])
            voice_id = str(body["voice_id"])
            seed_node_id = body.get("seed_node_id")
            if seed_node_id is not None and str(seed_node_id) in self.graph:
                s_existing = self.graph.get(str(seed_node_id))
                seed_val = int(s_existing.as_decimal()) if s_existing.kind == "decimal" else int(body.get("seed", 42))
            else:
                seed_val = int(body.get("seed", 42))
            created_seed_id: str | None = None

            # Ship-anchor fast-path BEFORE allocating any new seed node!
            anchored = self.runner.find_anchored_realization(
                self.graph,
                phrase_id,
                voice_id,
                seed=seed_val,
                engine_id=body.get("engine_id"),
                bpm_node_id=body.get("bpm_node_id"),
                key_node_id=body.get("key_node_id"),
                song_map_id=body.get("song_map_id"),
                lyrics_node_id=body.get("lyrics_node_id"),
                prefix_realization_id=body.get("prefix_realization_id"),
                section_name=str(body.get("section_name", "")),
                params=body.get("params"),
                sample_rate=int(body.get("sample_rate", 48000)),
            )
            if anchored is not None:
                return {
                    "node": self._serialize_node(anchored),
                    "audio_url": f"/api/audio/{anchored.payload['audio_sha256']}.wav",
                    "cache_hit": True,
                    "queued": False,
                    "warnings": [],
                }

            if seed_node_id is None:
                for n in self.graph.nodes(kind="realization"):
                    if not n.is_derived or n.origin is None or not hasattr(n.origin, "inputs"):
                        continue
                    inps = n.origin.inputs
                    if inps.get("phrase") == (phrase_id,) and inps.get("voice") == (voice_id,) and "seed" in inps:
                        cand_sid = inps["seed"][0]
                        cand_s = self.graph.get(cand_sid)
                        if (
                            cand_s.kind == "decimal"
                            and int(cand_s.as_decimal()) == seed_val
                            and len(self.graph.downstream(cand_sid, recursive=False)) <= 1
                        ):
                            seed_node_id = cand_sid
                            break
                if seed_node_id is None:
                    s_node = self.graph.create_node(
                        "decimal",
                        {"value": Decimal(str(seed_val)), "unit": "seed"},
                        name="",
                        label=f"Seed ({seed_val})",
                    )
                    seed_node_id = s_node.id
                    created_seed_id = s_node.id

            try:
                node, cache_hit = self.runner.prepare_realization_placeholder(
                    self.graph,
                    phrase_id,
                    voice_id,
                    bpm_node_id=body.get("bpm_node_id"),
                    key_node_id=body.get("key_node_id"),
                    song_map_id=body.get("song_map_id"),
                    lyrics_node_id=body.get("lyrics_node_id"),
                    seed_node_id=seed_node_id,
                    prefix_realization_id=body.get("prefix_realization_id"),
                    section_name=str(body.get("section_name", "")),
                    seed=seed_val,
                    params=body.get("params"),
                    engine_id=body.get("engine_id"),
                    sample_rate=int(body.get("sample_rate", 48000)),
                    name=str(body.get("name", "")),
                    label=str(body.get("label", "")),
                )
            except Exception:
                if created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                    self.graph.delete_node(created_seed_id)
                raise
            if cache_hit and created_seed_id and created_seed_id in self.graph and not self.graph.downstream(created_seed_id, recursive=False):
                self.graph.delete_node(created_seed_id)
            if not cache_hit:
                self._save()
            sha = str(node.payload.get("audio_sha256", ""))
            return {
                "node": self._serialize_node(node),
                "audio_url": f"/api/audio/{sha}.wav" if sha else "",
                "cache_hit": cache_hit,
                "queued": not cache_hit,
                "warnings": [],
            }

    def prepare_arrangement_placeholder(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Phase 1 for async `track.render`: return cache hit or empty `pending=True` placeholder (`SPEC-023`)."""
        with self._lock:
            track_id = str(body["track_id"])
            mixer_id = body.get("mixer_id")
            if mixer_id is None:
                master_node = self.graph.get_tag_node("project.master")
                mixer_id = master_node.id if master_node is not None and master_node.kind == "mix_board" else None
            node, cache_hit = self.runner.prepare_arrangement_placeholder(
                self.graph,
                track_id,
                str(mixer_id) if mixer_id else None,
                bpm_node_id=body.get("bpm_node_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            if not cache_hit:
                self._save()
            sha = str(node.payload.get("audio_sha256", ""))
            return {
                "node": self._serialize_node(node),
                "audio_url": f"/api/audio/{sha}.wav" if sha else "",
                "cache_hit": cache_hit,
                "queued": not cache_hit,
                "warnings": [],
            }

    def plan_stale_recompute(self, *, node_id: str | None = None, active_only: bool = False) -> list[str]:
        """Return topological list of stale derived node IDs to queue (`SPEC-023`)."""
        with self._lock:
            return list(self.runner.plan_stale_recompute_ids(self.graph, node_id=node_id, active_only=active_only))

    def execute_async_recompute_node(self, node_id: str) -> dict[str, Any]:
        """Lock-free 3-phase recompute for one node: snapshot (<2ms) -> compute (no lock!) -> commit (<1ms)."""
        with self._lock:
            job, did_inline, inline_warns = self.runner.snapshot_async_recompute(self.graph, node_id)
            if job is None:
                if did_inline:
                    self._save()
                node_d = self._serialize_node(self.graph.get(node_id)) if node_id in self.graph else None
                return {
                    "node_id": node_id,
                    "node": node_d,
                    "refreshed": did_inline,
                    "warnings": list(inline_warns),
                    "deleted": node_d is None,
                    "stale_after_commit": self.graph.is_stale(node_id) if node_id in self.graph else False,
                }

        # Phase 2: HEAVY AUDIO/DSP COMPUTE RUNS COMPLETELY OUTSIDE `self._lock`!
        payload, warns = self.runner.execute_async_job(job)

        # Phase 3: Commit in-place with exact snapshotted provenance hashes
        with self._lock:
            committed = self.runner.commit_async_job(self.graph, job, payload)
            if committed is None:
                return {
                    "node_id": node_id,
                    "node": None,
                    "refreshed": False,
                    "warnings": list(warns),
                    "deleted": True,
                    "stale_after_commit": False,
                }
            self._save()
            return {
                "node_id": node_id,
                "node": self._serialize_node(committed),
                "refreshed": True,
                "warnings": list(warns),
                "deleted": False,
                "stale_after_commit": self.graph.is_stale(committed.id),
            }

    def command_create_voice(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Create a new Super-Instrument `voice` node paired with its private `text` caption node."""
        with self._lock:
            role = str(body.get("role", "instrument")).strip().lower()
            if role not in ("vocal", "instrument"):
                role = "instrument"
            v_name = str(body.get("name", "New Vocal" if role == "vocal" else "New Instrument")).strip()
            default_eng = "finnish_svs" if role == "vocal" else "stem_synth"
            engine_id = str(body.get("engine_id", default_eng)).strip() or default_eng
            avail = list_available_adapters()
            if engine_id == "stem_synth":
                default_ref = DEFAULT_STEM_MODEL_REF
            elif engine_id == "finnish_svs":
                default_ref = "finnish_svs_v2"
            elif engine_id == "guide_synth":
                default_ref = "guide_synth"
            else:
                default_ref = "stage5_fi_vocal_xl" if role == "vocal" else "stage2_xl_super"
            model_ref = str(body.get("model_ref", default_ref)).strip()
            if engine_id == "stem_synth":
                inst = resolve_stem_instrument(str(body.get("instrument") or "piano"))
                rec_params: dict[str, Any] = {"instrument": inst}
            elif engine_id in ("finnish_svs", "wasm_synth", "guide_synth"):
                rec_params = {}
            else:
                rec_params = dict(avail[model_ref].spec.recommended_params) if model_ref in avail else (
                    {"steps": 32, "guidance_scale": 2.6, "decoder_scale": 0.82, "lyric_lora_scale": 1.0, "use_adg": True, "shift": 3.0}
                    if role == "vocal"
                    else {"steps": 24, "guidance_scale": 2.0, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0}
                )
            default_caption = (
                "clear expressive Finnish vocal, intimate dry close mic"
                if role == "vocal"
                else "clean dry solo acoustic instrument, studio close mic"
            )
            cap_text = str(body.get("caption", default_caption))
            cap_node = self.graph.create_node(
                "text",
                {"value": cap_text, "language": "en", "role": "caption"},
                name="",
                label=f"{v_name} Caption",
            )
            voice = self.graph.create_node(
                "voice",
                {
                    "name": v_name,
                    "role": role,
                    "caption": "",
                    "caption_node_id": cap_node.id,
                    "engine_id": engine_id,
                    "model_ref": model_ref,
                    "default_params": rec_params,
                },
                name=v_name,
                label=v_name,
            )
            self._save()
            return {"node": self._serialize_node(voice), "state": self.get_state()}

    def command_create_channel(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Create a new `mix_channel` with private unnamed `gain`, `pan`, and `fx_chain` nodes & attach to a board."""
        with self._lock:
            ch_name = str(body.get("name", "Channel")).strip() or "Channel"
            ch_key = str(body.get("channel_key", "")).strip()
            preset = str(body.get("preset", "")).strip()
            modules = FX_ROLE_PRESETS.get(preset, []) if preset else []
            g_node = self.graph.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
            p_node = self.graph.create_node("decimal", {"value": Decimal("0"), "unit": "pan"}, name="")
            fx_node = self.graph.create_node("fx_chain", {"modules": modules, "preset": preset}, name="")
            ch_payload: dict[str, Any] = {
                "name": ch_name,
                "gain_node_id": g_node.id,
                "pan_node_id": p_node.id,
                "fx_chain_node_id": fx_node.id,
                "sends": [],
            }
            if ch_key:
                ch_payload["channel_key"] = ch_key
            ch = self.graph.create_node(
                "mix_channel",
                ch_payload,
                name=ch_name,
                label=f"Mix: {ch_name}",
            )
            board_id = body.get("board_id")
            if board_id and str(board_id) in self.graph:
                board = self.graph.get(str(board_id))
                if board.kind == "mix_board" and board.is_editable:
                    bp = board.payload_copy()
                    bp["channel_ids"] = [*bp.get("channel_ids", []), ch.id]
                    self.graph.update_node(board.id, bp)
            self._save()
            return {"node": self._serialize_node(ch), "state": self.get_state()}

    def command_delete_channel(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Atomically detach & delete a `mix_channel` (cleaning board `channel_ids`, `sends`, and sidechain refs)."""
        with self._lock:
            ch_id = str(body["channel_id"])
            ch = self.graph.get(ch_id)
            if ch.kind != "mix_channel":
                raise TypeError(f"Expected `mix_channel` node, got `{ch.kind}` ({ch_id})")

            undo_depth = len(self.graph._undo_stack)
            orphan_send_lvl_ids: list[str] = []

            # 1. Detach from all mix_boards' channel_ids and sends
            for bd in list(self.graph.nodes(kind="mix_board")):
                if not bd.is_editable:
                    continue
                bp = bd.payload_copy()
                changed = False
                cids = list(bp.get("channel_ids") or ())
                if ch_id in cids:
                    bp["channel_ids"] = [c for c in cids if c != ch_id]
                    changed = True
                raw_sends = bp.get("sends")
                if isinstance(raw_sends, list):
                    kept = []
                    for s in raw_sends:
                        if s.get("target_channel_id") == ch_id:
                            changed = True
                            if s.get("level_node_id"):
                                orphan_send_lvl_ids.append(str(s["level_node_id"]))
                        else:
                            kept.append(s)
                    if changed:
                        bp["sends"] = kept
                if changed:
                    self.graph.update_node(bd.id, bp)

            # 2. Remove sends targeting this channel from all other mix_channels
            for other in list(self.graph.nodes(kind="mix_channel")):
                if other.id == ch_id or not other.is_editable:
                    continue
                raw_sends = other.payload.get("sends")
                if not isinstance(raw_sends, list):
                    continue
                if any(s.get("target_channel_id") == ch_id for s in raw_sends):
                    op = other.payload_copy()
                    kept = []
                    for s in op["sends"]:
                        if s.get("target_channel_id") == ch_id:
                            if s.get("level_node_id"):
                                orphan_send_lvl_ids.append(str(s["level_node_id"]))
                        else:
                            kept.append(s)
                    op["sends"] = kept
                    self.graph.update_node(other.id, op)

            # 3. Clear any fx_chain sidechain references pointing to this channel
            for fx in list(self.graph.nodes(kind="fx_chain")):
                if not fx.is_editable:
                    continue
                mods = fx.payload.get("modules") or []
                if any(m.get("sidechain_node_id") == ch_id for m in mods):
                    fp = fx.payload_copy()
                    for m in fp["modules"]:
                        if m.get("sidechain_node_id") == ch_id:
                            m.pop("sidechain_node_id", None)
                    self.graph.update_node(fx.id, fp)

            # 4. Delete the channel node itself (and any orphaned private send level nodes)
            deleted_ids = list(self.graph.delete_node(ch_id, cascade=True))
            for lvl_id in orphan_send_lvl_ids:
                if lvl_id in self.graph:
                    ln = self.graph.get(lvl_id)
                    if not ln.is_named and not self.graph.owner_ids(lvl_id) and not self.graph.tags_for_node(lvl_id):
                        deleted_ids.extend(self.graph.delete_node(lvl_id))

            # Collapse intermediate undo frames so one Ctrl+Z restores the channel + board/send wiring atomically
            if len(self.graph._undo_stack) > undo_depth + 1:
                del self.graph._undo_stack[undo_depth + 1 :]

            self._save()
            return {"deleted_ids": deleted_ids, "state": self.get_state()}

    def command_apply_fx(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            ex = self.runner.apply_fx_chain(
                self.graph,
                str(body["source_realization_id"]),
                str(body["fx_chain_id"]),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "state": self.get_state(),
            }

    def command_bounce_mix(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            ex = self.runner.bounce_mix_board(
                self.graph,
                str(body["board_id"]),
                bpm_node_id=body.get("bpm_node_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "state": self.get_state(),
            }

    def command_render_arrangement(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Render a `track` against a `mix_board` (`render(Track, Mixer) -> AudioClip`, Spec 007)."""
        with self._lock:
            track_id = str(body["track_id"])
            mixer_id = body.get("mixer_id")
            if mixer_id is None:
                master_node = self.graph.get_tag_node("project.master")
                mixer_id = master_node.id if master_node is not None and master_node.kind == "mix_board" else None
            ex = self.runner.render_track_against_mixer(
                self.graph,
                track_id,
                str(mixer_id) if mixer_id else None,
                bpm_node_id=body.get("bpm_node_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                name=str(body.get("name", "")),
                label=str(body.get("label", "")),
            )
            self._save()
            metrics = ex.node.payload.get("metrics") or {}
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "warnings": list(ex.warnings),
                "unmapped_channels": list(metrics.get("unmapped_channels") or ()),
                "state": self.get_state(),
            }

    def command_add_automation(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Create a private `curve` node and attach it to a `track` (validating non-overlap atomically)."""
        with self._lock:
            track_id = str(body["track_id"])
            tr = self.graph.get(track_id)
            if tr.kind != "track":
                raise TypeError(f"Expected `track` node, got `{tr.kind}` ({track_id})")
            param = str(body.get("param", "gain_db")).strip() or "gain_db"
            channel = str(body.get("channel", "master")).strip() or "master"
            unit = "dB" if param == "gain_db" else ("pan" if param == "pan" else str(body.get("unit", "")))
            dur_beats = Decimal(str(body.get("duration_beats", 4)))
            raw_points = body.get("points") or [{"beat": 0, "value": -12}, {"beat": dur_beats, "value": 0}]
            interpolation = str(body.get("interpolation", "linear"))
            curve_name = str(body.get("name", "")).strip()
            curve_label = str(body.get("label", "")).strip() or f"{channel}.{param}"

            curve_node = self.graph.create_node(
                "curve",
                {"points": raw_points, "target_param": param, "interpolation": interpolation, "unit": unit},
                name=curve_name,
                label=curve_label,
            )
            try:
                tp = tr.payload_copy()
                autos = list(tp.get("automations") or [])
                autos.append(
                    {
                        "auto_id": str(body.get("auto_id") or f"auto_{len(autos) + 1}_{curve_node.id[-4:]}"),
                        "curve_node_id": curve_node.id,
                        "lane_id": str(body.get("lane_id") or (tp["lanes"][-1]["lane_id"] if tp.get("lanes") else "lane_1")),
                        "channel": channel,
                        "param": param,
                        "start_beat": body.get("start_beat", 0),
                        "duration_beats": body.get("duration_beats", 4),
                        "label": curve_label,
                    }
                )
                tp["automations"] = autos
                updated = self.graph.update_node(track_id, tp)
            except Exception:
                # Roll back orphan private curve if track overlap validation rejected it!
                if curve_node.id in self.graph:
                    self.graph.delete_node(curve_node.id)
                raise
            self._save()
            return {
                "curve": self._serialize_node(curve_node),
                "track": self._serialize_node(updated),
                "state": self.get_state(),
            }

    def prepare_score_to_track_async(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Non-blocking `< 2 ms` Score→Track prep: creates `pending=True` take placeholders and returns queued IDs."""
        with self._lock:
            score_id = str(body["score_id"])
            res, queued_ids = self.runner.prepare_score_to_track_async(
                self.graph,
                score_id,
                seed=int(body.get("seed", 42)),
                track_name=str(body.get("track_name", "")),
                engine_override=(str(body["engine_id"]) if body.get("engine_id") else None),
                track_id=(str(body["track_id"]) if body.get("track_id") else None),
            )
            self._save()
            return {
                "track": self._serialize_node(res.track_node),
                "track_id": res.track_node.id,
                "realization_ids": list(res.realization_ids),
                "queued_ids": list(queued_ids),
                "rendered_count": res.rendered_count,
                "reused_count": res.reused_count,
                "warnings": list(res.warnings),
            }

    def command_score_to_track(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Render all active staves of a `score` node into a multi-lane `track` (`SPEC-032`)."""
        with self._lock:
            score_id = str(body["score_id"])
            res = self.runner.render_score_to_track(
                self.graph,
                score_id,
                seed=int(body.get("seed", 42)),
                track_name=str(body.get("track_name", "")),
                engine_override=(str(body["engine_id"]) if body.get("engine_id") else None),
                track_id=(str(body["track_id"]) if body.get("track_id") else None),
            )
            self._save()
            return {
                "track": self._serialize_node(res.track_node),
                "track_id": res.track_node.id,
                "realization_ids": list(res.realization_ids),
                "rendered_count": res.rendered_count,
                "reused_count": res.reused_count,
                "warnings": list(res.warnings),
            }

    def command_bounce_track(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            track_id = str(body["track_id"])
            ex = self.runner.bounce_track(
                self.graph,
                track_id,
                bpm_node_id=body.get("bpm_node_id"),
                song_map_id=body.get("song_map_id"),
                sample_rate=int(body.get("sample_rate", 48000)),
                label=str(body.get("label", "")),
            )
            channel_id = body.get("assign_channel_id")
            if channel_id and channel_id in self.graph:
                ch = self.graph.get(str(channel_id))
                if ch.kind == "mix_channel" and ch.is_editable:
                    cp = ch.payload_copy()
                    cp["placements"] = [{"realization_id": ex.node.id, "start_bar": 0}]
                    self.graph.update_node(ch.id, cp)
            self._save()
            return {
                "node": self._serialize_node(ex.node),
                "audio_url": f"/api/audio/{ex.node.payload['audio_sha256']}.wav",
                "cache_hit": ex.cache_hit,
                "state": self.get_state(),
            }

    def command_fork_render(self, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """Fork an existing derived realization with a new Voice (1-click model upgrade / A/B)."""
        with self._lock:
            src = self.graph.get(node_id)
            if not src.is_derived or src.origin is None:
                raise ValueError(f"Node `{node_id}` is not a derived realization")
            assert hasattr(src.origin, "inputs")
            inputs = src.origin.inputs
            phrase_id = str(body.get("phrase_id") or inputs["phrase"][0])
            voice_id = str(body.get("voice_id") or inputs["voice"][0])
            lyrics_id = body.get("lyrics_node_id") or (inputs["lyrics"][0] if "lyrics" in inputs else None)
            seed = int(body.get("seed", src.origin.params.get("seed", 42)))
            engine_id = body.get("engine_id")
            return self.command_render(
                {
                    "phrase_id": phrase_id,
                    "voice_id": voice_id,
                    "lyrics_node_id": lyrics_id,
                    "section_name": str(body.get("section_name", src.payload.get("section_name", ""))),
                    "seed": seed,
                    "engine_id": engine_id,
                    "params": body.get("params"),
                    "label": body.get("label", ""),
                }
            )


def _error_response(exc: Exception) -> tuple[int, dict[str, Any]]:
    if isinstance(exc, ImmutableNodeError):
        return HTTPStatus.CONFLICT, {"error": str(exc), "code": "IMMUTABLE_NODE", "hint": "thaw"}
    if isinstance(exc, OverlappingAutomationError):
        return HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "OVERLAPPING_AUTOMATION"}
    if isinstance(exc, EmptyLyricsError):
        return HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "EMPTY_LYRICS"}
    if isinstance(exc, (MissingNodeError, FileNotFoundError, KeyError)):
        return HTTPStatus.NOT_FOUND, {"error": str(exc), "code": "MISSING_NODE"}
    if isinstance(exc, (CycleError, InvalidThawError, DuplicateNodeError, NodeInUseError)):
        return HTTPStatus.CONFLICT, {"error": str(exc), "code": type(exc).__name__.upper()}
    if isinstance(exc, (PayloadValidationError, UnknownNodeKindError, ValueError, TypeError, json.JSONDecodeError)):
        return HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "BAD_REQUEST"}
    return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}", "code": "INTERNAL_ERROR"}


def make_handler(app: StudioApp) -> type[BaseHTTPRequestHandler]:
    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(int(status))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON request body must be an object")
            return data

        def _serve_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            target = (_STATIC_DIR / clean).resolve()
            if not str(target).startswith(str(_STATIC_DIR.resolve())) or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Static asset not found"})
                return
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _serve_audio(self, sha: str) -> None:
            path = app.blob_store.path_for(sha)
            if not path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Audio blob {sha} not found"})
                return
            data = path.read_bytes()
            total = len(data)
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                spec = range_hdr[6:].split(",")[0].strip()
                start_s, end_s = spec.split("-", 1)
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else total - 1
                end = min(end, total - 1)
                chunk = data[start : end + 1]
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.end_headers()
                self.wfile.write(chunk)
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(total))
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/state":
                    app.sync_from_disk_if_changed()
                    self._send_json(HTTPStatus.OK, app.get_state())
                    return
                if path == "/api/wasm-cartridges":
                    self._send_json(HTTPStatus.OK, {"cartridges": [c.to_summary_dict() for c in discover_cartridges()]})
                    return
                m_wasm = _WASM_MODULE_RE.match(path)
                if m_wasm:
                    cart = resolve_cartridge(m_wasm.group(1))
                    data = cart.wasm_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/wasm")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                m_wav = _SHA_WAV_RE.match(path)
                if m_wav:
                    self._serve_audio(m_wav.group(1))
                    return
                m_vlib = _VOICE_LIB_AUDIO_RE.match(path)
                if m_vlib:
                    fn = Path(m_vlib.group(1)).name
                    fp = _voice_library_dir() / fn
                    if not fp.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Voice reference {fn} not found"})
                        return
                    data = fp.read_bytes()
                    ctype = "audio/flac" if fp.suffix.lower() == ".flac" else "audio/wav"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if path in ("/", "/index.html"):
                    self._serve_static("index.html")
                    return
                if path.startswith("/static/"):
                    self._serve_static(path[len("/static/") :])
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
            except Exception as exc:  # noqa: BLE001
                code, err = _error_response(exc)
                self._send_json(code, err)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
                if path == "/api/nodes":
                    self._send_json(HTTPStatus.CREATED, app.create_node(body))
                    return
                if path == "/api/tags":
                    self._send_json(HTTPStatus.OK, app.bind_tag(body))
                    return
                if path == "/api/undo":
                    self._send_json(HTTPStatus.OK, app.undo())
                    return
                if path == "/api/redo":
                    self._send_json(HTTPStatus.OK, app.redo())
                    return
                if path == "/api/analyze/finnish":
                    self._send_json(HTTPStatus.OK, app.analyze_finnish(body))
                    return
                if path == "/api/voice-library/upload":
                    fn_raw = str(body.get("filename", "")).strip()
                    b64 = str(body.get("data_base64", "")).strip()
                    if not fn_raw or not b64:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing filename or data_base64"})
                        return
                    ext = Path(fn_raw).suffix.lower()
                    if ext not in (".wav", ".flac"):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Only .wav and .flac voice references are supported"})
                        return
                    safe_stem = re.sub(r"[^A-Za-z0-9_\-]+", "_", Path(fn_raw).stem).strip("_") or "custom_voice"
                    raw_bytes = base64.b64decode(b64, validate=True)
                    if len(raw_bytes) > 25 * 1024 * 1024:
                        self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Voice sample exceeds 25 MB limit"})
                        return
                    vdir = _voice_library_dir()
                    vdir.mkdir(parents=True, exist_ok=True)
                    dest = vdir / f"{safe_stem}{ext}"
                    dest.write_bytes(raw_bytes)
                    item = {
                        "id": dest.stem,
                        "label": dest.stem.replace("_", " ").title(),
                        "file": dest.name,
                        "path": str(dest.resolve()),
                        "preview_url": f"/api/voice-library/audio/{dest.name}",
                        "role": "vocal",
                        "source": "local",
                    }
                    self._send_json(HTTPStatus.CREATED, {"voice": item, "state": app.get_state()})
                    return
                if path == "/api/wasm-cartridges/upload":
                    fn_raw = str(body.get("filename", "")).strip()
                    b64 = str(body.get("data_base64", "")).strip()
                    if not fn_raw or not b64:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing filename or data_base64"})
                        return
                    if not fn_raw.lower().endswith((".sswasm.zip", ".zip")):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected a .sswasm.zip archive"})
                        return
                    raw_bytes = base64.b64decode(b64, validate=True)
                    if len(raw_bytes) > 16 * 1024 * 1024:
                        self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Cartridge archive exceeds 16 MB limit"})
                        return
                    import tempfile

                    with tempfile.TemporaryDirectory(prefix="ss_wasm_up_") as td:
                        zpath = Path(td) / Path(fn_raw).name
                        zpath.write_bytes(raw_bytes)
                        cart = import_sswasm_archive(zpath)
                    self._send_json(HTTPStatus.CREATED, {"cartridge": cart.to_summary_dict(), "state": app.get_state()})
                    return
                if path == "/api/commands/detect-key":
                    self._send_json(HTTPStatus.OK, app.command_detect_key(body))
                    return
                if path == "/api/commands/render":
                    self._send_json(HTTPStatus.OK, app.command_render(body))
                    return
                if path == "/api/commands/bounce-track":
                    self._send_json(HTTPStatus.OK, app.command_bounce_track(body))
                    return
                if path == "/api/commands/render-arrangement":
                    self._send_json(HTTPStatus.OK, app.command_render_arrangement(body))
                    return
                if path == "/api/commands/add-automation":
                    self._send_json(HTTPStatus.CREATED, app.command_add_automation(body))
                    return
                if path == "/api/commands/create-voice":
                    self._send_json(HTTPStatus.CREATED, app.command_create_voice(body))
                    return
                if path == "/api/commands/create-channel":
                    self._send_json(HTTPStatus.CREATED, app.command_create_channel(body))
                    return
                if path == "/api/commands/delete-channel":
                    self._send_json(HTTPStatus.OK, app.command_delete_channel(body))
                    return
                if path == "/api/commands/apply-fx":
                    self._send_json(HTTPStatus.OK, app.command_apply_fx(body))
                    return
                if path == "/api/commands/bounce-mix":
                    self._send_json(HTTPStatus.OK, app.command_bounce_mix(body))
                    return
                if path == "/api/commands/recompute-all":
                    self._send_json(HTTPStatus.OK, app.recompute_all_stale(body))
                    return
                if path == "/api/commands/prune-unused":
                    self._send_json(HTTPStatus.OK, app.prune_unused_takes())
                    return

                m_recomp = re.match(r"^/api/nodes/([^/]+)/recompute$", path)
                if m_recomp:
                    nid = urllib.parse.unquote(m_recomp.group(1))
                    self._send_json(HTTPStatus.OK, app.recompute_node(nid))
                    return

                m_thaw = re.match(r"^/api/nodes/([^/]+)/thaw$", path)
                if m_thaw:
                    nid = urllib.parse.unquote(m_thaw.group(1))
                    self._send_json(HTTPStatus.CREATED, app.thaw_node(nid, body))
                    return
                m_det = re.match(r"^/api/nodes/([^/]+)/detach-thaw$", path)
                if m_det:
                    nid = urllib.parse.unquote(m_det.group(1))
                    self._send_json(HTTPStatus.OK, app.detach_thaw(nid))
                    return
                m_fork = re.match(r"^/api/nodes/([^/]+)/fork$", path)
                if m_fork:
                    nid = urllib.parse.unquote(m_fork.group(1))
                    self._send_json(HTTPStatus.OK, app.command_fork_render(nid, body))
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
            except Exception as exc:  # noqa: BLE001
                code, err = _error_response(exc)
                self._send_json(code, err)

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
                m_node = re.match(r"^/api/nodes/([^/]+)$", path)
                if m_node:
                    nid = urllib.parse.unquote(m_node.group(1))
                    self._send_json(HTTPStatus.OK, app.update_node(nid, body))
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
            except Exception as exc:  # noqa: BLE001
                code, err = _error_response(exc)
                self._send_json(code, err)

        def do_PATCH(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
                m_meta = re.match(r"^/api/nodes/([^/]+)/metadata$", path)
                if m_meta:
                    nid = urllib.parse.unquote(m_meta.group(1))
                    self._send_json(HTTPStatus.OK, app.update_metadata(nid, body))
                    return
                m_name = re.match(r"^/api/nodes/([^/]+)/name$", path)
                if m_name:
                    nid = urllib.parse.unquote(m_name.group(1))
                    self._send_json(HTTPStatus.OK, app.rename_node(nid, body))
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
            except Exception as exc:  # noqa: BLE001
                code, err = _error_response(exc)
                self._send_json(code, err)

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            try:
                m_node = re.match(r"^/api/nodes/([^/]+)$", path)
                if m_node:
                    nid = urllib.parse.unquote(m_node.group(1))
                    cascade_vals = query.get("cascade", ["false"])
                    cascade = str(cascade_vals[0]).lower() in ("1", "true", "yes")
                    self._send_json(HTTPStatus.OK, app.delete_node(nid, cascade=cascade))
                    return
                m_tag = re.match(r"^/api/tags/(.+)$", path)
                if m_tag:
                    tag = urllib.parse.unquote(m_tag.group(1))
                    self._send_json(HTTPStatus.OK, app.unbind_tag(tag))
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}"})
            except Exception as exc:  # noqa: BLE001
                code, err = _error_response(exc)
                self._send_json(code, err)

    return StudioHandler


def create_http_server(
    project_dir: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    engines: Mapping[str, AudioEngine] | None = None,
) -> tuple[ThreadingHTTPServer, StudioApp]:
    app = StudioApp(project_dir, engines=engines)
    server = ThreadingHTTPServer((host, port), make_handler(app))
    return server, app


def run_server(project_dir: Path | str, *, host: str = "127.0.0.1", port: int = 8787) -> None:
    server, app = create_http_server(project_dir, host=host, port=port)
    print(f"Super Studio running at http://{host}:{port}  (project: {app.project_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Super Studio...", flush=True)
    finally:
        server.server_close()
