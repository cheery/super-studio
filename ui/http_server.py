"""HTTP API handler & local server entrypoint for Super Studio (`ui/http_server.py`)."""
from __future__ import annotations

import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
from typing import Any, Mapping, TYPE_CHECKING
import urllib.parse

from core import (
    CycleError,
    DuplicateNodeError,
    EmptyLyricsError,
    ImmutableNodeError,
    InvalidThawError,
    MissingNodeError,
    NodeInUseError,
    OverlappingAutomationError,
    PayloadValidationError,
    UnknownNodeKindError,
)
from engine.protocol import AudioEngine
from engine.svs_engine import default_svs_search_roots
from engine.wasm_cartridge import (
    discover_cartridges,
    import_sswasm_archive,
    resolve_cartridge,
)
if TYPE_CHECKING:
    from .server import StudioApp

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


def _get_studio_app_cls() -> Any:
    from .server import StudioApp
    return StudioApp


def create_http_server(
    project_dir: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    engines: Mapping[str, AudioEngine] | None = None,
    clean_starter: bool = False,
) -> tuple[ThreadingHTTPServer, StudioApp]:
    app = _get_studio_app_cls()(project_dir, engines=engines, clean_starter=clean_starter)
    server = ThreadingHTTPServer((host, port), make_handler(app))
    return server, app


def run_server(
    project_dir: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    clean_starter: bool = True,
) -> None:
    server, app = create_http_server(project_dir, host=host, port=port, clean_starter=clean_starter)
    print(f"Super Studio running at http://{host}:{port}  (project: {app.project_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Super Studio...", flush=True)
    finally:
        server.server_close()
