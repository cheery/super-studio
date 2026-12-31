"""Portable Gestate WASM Audio FX Cartridge Loader, Sandbox & Processor (`WRK-037` / `SPEC-033`).

Implements `super-studio-wasm-fx/v1`:
  - Audio-in -> audio-out Gestate `.wasm` effect cartridges (`models/wasm_fx/<id>/`).
  - Reuses the exact pure-Python LEB128 import validator (`validate_wasm_imports`) and
    `ALLOWED_WASM_IMPORTS` security sandbox from `engine/wasm_cartridge.py`.
  - Runs via a persistent warm Node.js V8 WebAssembly worker (`engine/wasm_worker.mjs --serve`,
    `mode="audio_fx"`) over raw interleaved float32 PCM files for low-latency offline & live FX.
"""
from __future__ import annotations

import atexit
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Mapping, Sequence
import zipfile

import numpy as np

from .audio_io import ensure_stereo_f32, resample_linear
from .wasm_cartridge import (
    CartridgeKnob,
    CartridgePreset,
    MAX_STATE_BYTES,
    UnsafeWasmImportError,
    WasmCartridgeError,
    _iter_cartridge_dirs,
    is_safe_cartridge_id,
    parse_cartridge_presets,
    parse_cartridge_tags,
    validate_wasm_imports,
)

FX_CARTRIDGE_FORMAT_VERSION = "super-studio-wasm-fx/v1"
WASM_FX_ABI_GESTATE_V1 = "gestate-fx-block-v1"

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WASM_FX_DIRS: tuple[Path, ...] = (
    REPO_ROOT / "models" / "wasm_fx",
    Path.home() / "super-studio-models" / "wasm_fx",
    Path.home() / ".super-studio" / "wasm_fx",
)
WORKER_SCRIPT = Path(__file__).resolve().parent / "wasm_worker.mjs"


@dataclass(frozen=True)
class WasmFxCartridge:
    """Validated, ready-to-run Gestate WASM audio-effect cartridge (`super-studio-wasm-fx/v1`)."""

    id: str
    name: str
    category: str
    author: str
    license: str
    version: str
    default_tail_sec: float
    cartridge_dir: Path
    manifest_path: Path
    wasm_path: Path
    wasm_sha256: str
    manifest_sha256: str
    abi: str
    sample_rate: int
    in_channels: int
    out_channels: int
    in_l_slot: int
    in_r_slot: int
    state_bytes: int
    slot_count: int
    slot_types: tuple[str, ...]
    imports: tuple[str, ...]
    knobs: tuple[CartridgeKnob, ...] = ()
    presets: tuple[CartridgePreset, ...] = ()
    family: str = ""
    tags: tuple[str, ...] = ()
    description: str = ""
    source_path: Path | None = None

    def default_knob_values(self) -> dict[str, float]:
        return {k.id: float(k.default) for k in self.knobs}

    def resolve_preset(self, preset_id: str) -> CartridgePreset | None:
        key = str(preset_id or "").strip().lower()
        for p in self.presets:
            if p.id.lower() == key or p.label.lower() == key:
                return p
        return None

    def resolve_knobs(self, overrides: Mapping[str, Any] | None = None) -> dict[str, float]:
        out = self.default_knob_values()
        if overrides:
            knob_by_id = {k.id: k for k in self.knobs}
            for k_id, raw_v in overrides.items():
                spec = knob_by_id.get(str(k_id))
                if spec is not None:
                    try:
                        out[spec.id] = spec.clamp_value(float(raw_v))
                    except (TypeError, ValueError):
                        pass
        return out

    def build_init_slots(self, knob_values: Mapping[str, Any] | None = None) -> list[float]:
        slots = [0.0] * self.slot_count
        resolved = self.resolve_knobs(knob_values)
        for k in self.knobs:
            if 0 <= k.slot < self.slot_count:
                slots[k.slot] = float(resolved.get(k.id, k.default))
        return slots

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "family": self.family or self.category,
            "tags": list(self.tags),
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "default_tail_sec": self.default_tail_sec,
            "sample_rate": self.sample_rate,
            "in_channels": self.in_channels,
            "out_channels": self.out_channels,
            "slot_count": self.slot_count,
            "wasm_sha256": self.wasm_sha256,
            "manifest_sha256": self.manifest_sha256,
            "knobs": [k.to_dict() for k in self.knobs],
            "presets": [p.to_dict() for p in self.presets],
            "has_source": self.source_path is not None and self.source_path.is_file(),
        }


# ---------------------------------------------------------------------------
# Loading, Validation & Discovery
# ---------------------------------------------------------------------------


_FX_CARTRIDGE_CACHE_LOCK = threading.Lock()
_FX_CARTRIDGE_CACHE: dict[str, tuple[tuple[int, int, int, int], WasmFxCartridge]] = {}


def load_fx_cartridge(path: Path | str) -> WasmFxCartridge:
    """Load and security-validate a `super-studio-wasm-fx/v1` cartridge directory or `cartridge.json`."""
    p = Path(path).expanduser().resolve()
    manifest_path = p if p.is_file() else (p / "cartridge.json")
    if not manifest_path.is_file():
        raise WasmCartridgeError(f"FX cartridge manifest not found: {manifest_path}")
    cart_dir = manifest_path.parent
    cache_key = str(manifest_path)
    try:
        m_st = manifest_path.stat()
    except OSError as exc:
        raise WasmCartridgeError(f"FX cartridge manifest not found: {manifest_path}") from exc
    with _FX_CARTRIDGE_CACHE_LOCK:
        hit = _FX_CARTRIDGE_CACHE.get(cache_key)
    if hit is not None:
        sig_cached, cart_cached = hit
        try:
            w_st = cart_cached.wasm_path.stat()
            if sig_cached == (m_st.st_mtime_ns, m_st.st_size, w_st.st_mtime_ns, w_st.st_size):
                return cart_cached
        except OSError:
            pass
    raw_bytes = manifest_path.read_bytes()
    manifest_sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise WasmCartridgeError(f"Invalid JSON in {manifest_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WasmCartridgeError(f"FX cartridge manifest must be a JSON object: {manifest_path}")

    fmt = str(data.get("format", "")).strip()
    if fmt != FX_CARTRIDGE_FORMAT_VERSION:
        raise WasmCartridgeError(
            f"Unsupported FX cartridge format {fmt!r} (expected {FX_CARTRIDGE_FORMAT_VERSION!r})"
        )

    cid = str(data.get("id", "")).strip()
    if not is_safe_cartridge_id(cid):
        raise WasmCartridgeError(f"Invalid FX cartridge id {cid!r}")

    wasm_sec = data.get("wasm")
    if not isinstance(wasm_sec, dict):
        raise WasmCartridgeError(f"Missing `wasm` section in {manifest_path}")

    wasm_rel = str(wasm_sec.get("file", "fx.wasm")).strip()
    wasm_path = (cart_dir / wasm_rel).resolve()
    try:
        wasm_path.relative_to(cart_dir)
    except ValueError as exc:
        raise WasmCartridgeError(f"WASM path escapes cartridge directory: {wasm_rel!r}") from exc
    if not wasm_path.is_file():
        raise WasmCartridgeError(f"WASM binary missing: {wasm_path}")

    wasm_bytes = wasm_path.read_bytes()
    actual_sha = hashlib.sha256(wasm_bytes).hexdigest()
    expected_sha = str(wasm_sec.get("sha256", "")).strip().lower()
    if expected_sha and expected_sha != actual_sha:
        raise WasmCartridgeError(
            f"SHA-256 mismatch for {wasm_path.name}: manifest={expected_sha[:12]} != actual={actual_sha[:12]}"
        )

    declared_imports = wasm_sec.get("imports")
    actual_imports = validate_wasm_imports(
        wasm_bytes,
        declared_imports if isinstance(declared_imports, list) else None,
    )

    abi = str(wasm_sec.get("abi", WASM_FX_ABI_GESTATE_V1)).strip()
    if abi != WASM_FX_ABI_GESTATE_V1:
        raise WasmCartridgeError(f"Unsupported FX ABI {abi!r} (expected {WASM_FX_ABI_GESTATE_V1!r})")

    sr = int(wasm_sec.get("sample_rate", 48000))
    in_ch = int(wasm_sec.get("in_channels", 2))
    out_ch = int(wasm_sec.get("out_channels", 2))
    if in_ch not in (1, 2) or out_ch not in (1, 2):
        raise WasmCartridgeError(f"FX channels must be 1 or 2, got in={in_ch}, out={out_ch}")

    state_bytes = int(wasm_sec.get("state_bytes", 4096))
    if state_bytes < 0 or state_bytes > MAX_STATE_BYTES:
        raise WasmCartridgeError(f"Invalid state_bytes={state_bytes}")

    slot_count = int(wasm_sec.get("slot_count", 1))
    if slot_count < 1 or slot_count > 128:
        raise WasmCartridgeError(f"Invalid slot_count={slot_count}")

    in_l_slot = int(wasm_sec.get("in_l_slot", 0))
    in_r_slot = int(wasm_sec.get("in_r_slot", 1 if in_ch == 2 else -1))
    if not (0 <= in_l_slot < slot_count):
        raise WasmCartridgeError(f"in_l_slot={in_l_slot} out of range [0, {slot_count})")
    if in_ch == 2 and not (0 <= in_r_slot < slot_count):
        raise WasmCartridgeError(f"in_r_slot={in_r_slot} out of range [0, {slot_count})")

    raw_types = wasm_sec.get("slot_types") or (["Float"] * slot_count)
    slot_types = tuple(str(t) for t in raw_types[:slot_count])
    if len(slot_types) < slot_count:
        slot_types = slot_types + ("Float",) * (slot_count - len(slot_types))

    knobs: list[CartridgeKnob] = []
    seen_knob_ids: set[str] = set()
    for raw_k in data.get("knobs") or ():
        if not isinstance(raw_k, dict):
            continue
        k_slot = int(raw_k.get("slot", -1))
        if not (0 <= k_slot < slot_count):
            raise WasmCartridgeError(f"Knob slot {k_slot} out of range [0, {slot_count})")
        k_id = str(raw_k.get("id", f"knob_{k_slot}")).strip()
        if k_id in seen_knob_ids:
            continue
        seen_knob_ids.add(k_id)
        knobs.append(
            CartridgeKnob(
                slot=k_slot,
                id=k_id,
                label=str(raw_k.get("label") or k_id),
                default=float(raw_k.get("default", 0.5)),
                min_val=float(raw_k.get("min", 0.0)),
                max_val=float(raw_k.get("max", 1.0)),
                step=float(raw_k.get("step", 0.05)),
                curve=str(raw_k.get("curve", "linear")),
                value_type=str(raw_k.get("type", "Float")),
            )
        )

    src_cand = cart_dir / "source.ges"
    cart_obj = WasmFxCartridge(
        id=cid,
        name=str(data.get("name") or cid),
        category=str(data.get("category") or "fx"),
        author=str(data.get("author") or "unknown"),
        license=str(data.get("license") or ""),
        version=str(data.get("version") or "1.0.0"),
        default_tail_sec=max(0.0, float(data.get("default_tail_sec", 0.0))),
        cartridge_dir=cart_dir,
        manifest_path=manifest_path,
        wasm_path=wasm_path,
        wasm_sha256=actual_sha,
        manifest_sha256=manifest_sha,
        abi=abi,
        sample_rate=sr,
        in_channels=in_ch,
        out_channels=out_ch,
        in_l_slot=in_l_slot,
        in_r_slot=in_r_slot,
        state_bytes=state_bytes,
        slot_count=slot_count,
        slot_types=slot_types,
        imports=actual_imports,
        knobs=tuple(knobs),
        presets=parse_cartridge_presets(data.get("presets"), knobs),
        family=str(data.get("family") or data.get("category") or "fx").strip().lower(),
        tags=parse_cartridge_tags(data.get("tags")),
        description=str(data.get("description") or "").strip(),
        source_path=src_cand if src_cand.is_file() else None,
    )
    try:
        w_st2 = wasm_path.stat()
        with _FX_CARTRIDGE_CACHE_LOCK:
            if len(_FX_CARTRIDGE_CACHE) >= 256:
                _FX_CARTRIDGE_CACHE.clear()
            _FX_CARTRIDGE_CACHE[cache_key] = ((m_st.st_mtime_ns, m_st.st_size, w_st2.st_mtime_ns, w_st2.st_size), cart_obj)
    except OSError:
        pass
    return cart_obj


_PROJECT_WASM_FX_DIR: Path | None = None


def set_project_wasm_fx_search_dir(root: Path | str | None) -> None:
    """Pin an optional project-local `project/wasm_fx/` directory ahead of global FX dirs (`SPEC-042`)."""
    global _PROJECT_WASM_FX_DIR
    _PROJECT_WASM_FX_DIR = Path(root).expanduser().resolve() if root is not None else None


def default_wasm_fx_search_dirs() -> list[Path]:
    """Return ordered FX search directories with optional project-local `wasm_fx/` first."""
    dirs: list[Path] = []
    if _PROJECT_WASM_FX_DIR is not None:
        dirs.append(_PROJECT_WASM_FX_DIR)
    dirs.extend(DEFAULT_WASM_FX_DIRS)
    return dirs


def discover_fx_cartridges(search_dirs: Sequence[Path | str] | None = None) -> list[WasmFxCartridge]:
    """Scan configured FX cartridge directories and return validated `WasmFxCartridge`s sorted by ID."""
    dirs = [Path(d).expanduser() for d in (search_dirs if search_dirs is not None else default_wasm_fx_search_dirs())]
    by_id: dict[str, WasmFxCartridge] = {}
    for root in dirs:
        for child in _iter_cartridge_dirs(root):
            try:
                cart = load_fx_cartridge(child)
                by_id.setdefault(cart.id, cart)
            except WasmCartridgeError:
                continue
    return [by_id[k] for k in sorted(by_id.keys())]


def resolve_fx_cartridge(
    cartridge_id: str,
    search_dirs: Sequence[Path | str] | None = None,
    *,
    expected_sha256: str | None = None,
) -> WasmFxCartridge:
    """Resolve a `WasmFxCartridge` by ID or direct directory path (with optional `sha256` collision pinning)."""
    raw = str(cartridge_id or "").strip()
    want_sha = str(expected_sha256 or "").strip().lower()
    if not raw:
        raise WasmCartridgeError("FX cartridge_id must not be empty")
    cand_path = Path(raw).expanduser()
    if cand_path.exists():
        return load_fx_cartridge(cand_path)
    dirs = [Path(d).expanduser() for d in (search_dirs if search_dirs is not None else default_wasm_fx_search_dirs())]
    fallback: WasmFxCartridge | None = None
    for root in dirs:
        for child in _iter_cartridge_dirs(root):
            try:
                c = load_fx_cartridge(child)
            except WasmCartridgeError:
                continue
            if c.id == raw or c.name.lower() == raw.lower():
                if want_sha and c.wasm_sha256.lower() == want_sha:
                    return c
                if fallback is None:
                    fallback = c
    if fallback is not None:
        return fallback
    raise WasmCartridgeError(f"WASM FX cartridge `{raw}` not found")


def import_sswasmfx_archive(zip_path: Path | str, dest_root: Path | str | None = None) -> WasmFxCartridge:
    """Safely inspect, validate (before install!), and unpack a `.sswasmfx.zip` FX bundle."""
    zp = Path(zip_path).expanduser().resolve()
    if not zp.is_file():
        raise WasmCartridgeError(f"Archive not found: {zp}")
    dest_base = Path(dest_root).expanduser().resolve() if dest_root else DEFAULT_WASM_FX_DIRS[0]
    with tempfile.TemporaryDirectory(prefix="ss-wasm-fx-import-") as td:
        tmp = Path(td)
        with zipfile.ZipFile(zp, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                target = (tmp / info.filename).resolve()
                target.relative_to(tmp)  # zip-slip guard
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))
        manifests = list(tmp.rglob("cartridge.json"))
        if not manifests:
            raise WasmCartridgeError(f"No `cartridge.json` inside archive: {zp}")
        src_dir = manifests[0].parent
        validated = load_fx_cartridge(src_dir)
        final_dir = dest_base / validated.id
        if final_dir.exists():
            shutil.rmtree(final_dir)
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_dir, final_dir)
        return load_fx_cartridge(final_dir)


# ---------------------------------------------------------------------------
# Persistent Warm V8 WebAssembly FX Worker Client
# ---------------------------------------------------------------------------


class _WasmFxWorkerClient:
    """Thread-safe persistent Node.js V8 worker (`engine/wasm_worker.mjs --serve`) for `audio_fx`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        node = shutil.which("node")
        if not node:
            raise RuntimeError("`node` binary not found in PATH — required for WASM FX processing")
        self._proc = subprocess.Popen(
            [node, str(WORKER_SCRIPT), "--serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        return self._proc

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started()
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps(job) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                err = proc.stderr.read() if proc.stderr else ""
                self.close()
                raise RuntimeError(f"WASM FX worker exited unexpectedly: {err.strip()}")
            res = json.loads(line)
            if not res.get("ok"):
                raise RuntimeError(f"WASM FX execution failed: {res.get('error', 'unknown error')}")
            return res

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    self._proc.stdin.flush()
                self._proc.wait(timeout=1.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None


class _WasmFxWorkerPool:
    """Multi-process pool of persistent warm Node.js V8 workers (`engine/wasm_worker.mjs --serve`).

    Lazily spawns up to `max_workers` workers on demand so concurrent Mixer channel FX threads
    run genuinely in parallel across CPU cores instead of serializing behind one lock (`BUG-054`).
    """

    def __init__(self, max_workers: int | None = None) -> None:
        n_cpu = os.cpu_count() or 4
        self._max_workers = max(2, min(8, int(max_workers or n_cpu)))
        self._idle: queue.LifoQueue[_WasmFxWorkerClient] = queue.LifoQueue()
        self._all: list[_WasmFxWorkerClient] = []
        self._create_lock = threading.Lock()
        self._sem = threading.Semaphore(self._max_workers)

    def _acquire(self) -> _WasmFxWorkerClient:
        self._sem.acquire()
        try:
            return self._idle.get_nowait()
        except queue.Empty:
            with self._create_lock:
                worker = _WasmFxWorkerClient()
                self._all.append(worker)
                return worker

    def _release(self, worker: _WasmFxWorkerClient) -> None:
        self._idle.put(worker)
        self._sem.release()

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        worker = self._acquire()
        try:
            return worker.run_job(job)
        finally:
            self._release(worker)

    def close(self) -> None:
        with self._create_lock:
            workers = list(self._all)
            self._all.clear()
        for w in workers:
            w.close()


_FX_WORKER = _WasmFxWorkerPool()
atexit.register(_FX_WORKER.close)


def _fast_ipc_temp_root() -> str | None:
    """Prefer `/dev/shm` RAM tmpfs on Linux when writable to avoid disk I/O for large PCM buffers."""
    shm = Path("/dev/shm")
    if shm.is_dir() and os.access(shm, os.W_OK | os.X_OK):
        return str(shm)
    return None


def _active_audio_span(buf: np.ndarray, threshold: float = 1e-7) -> tuple[int, int] | None:
    """Find `(first_active_frame, last_active_frame_excl)` in `< 2 ms` via vectorized block scan."""
    n = len(buf)
    if n == 0:
        return None
    blk = 256
    n_blk = n // blk
    active_blocks: np.ndarray | None = None
    if n_blk > 0:
        head = buf[: n_blk * blk].reshape(n_blk, blk * 2)
        active_blocks = np.flatnonzero(np.max(np.abs(head), axis=1) > threshold)
    rem_active = bool(n_blk * blk < n and float(np.max(np.abs(buf[n_blk * blk :]))) > threshold)
    if (active_blocks is None or len(active_blocks) == 0) and not rem_active:
        return None
    first_f = int(active_blocks[0]) * blk if (active_blocks is not None and len(active_blocks) > 0) else n_blk * blk
    last_f = n if rem_active else min(n, (int(active_blocks[-1]) + 1) * blk)
    return first_f, last_f


def process_wasm_fx_chain(
    audio: np.ndarray,
    sample_rate: int,
    stages: Sequence[tuple[Any, ...]],
    *,
    extend_tail: bool = True,
    search_dirs: Sequence[Path | str] | None = None,
) -> tuple[np.ndarray, float, dict[str, Any]]:
    """Process stereo float32 audio through one or more consecutive Gestate WASM FX cartridges
    in a single worker pass, trimming leading/trailing silence for bit-exact multi-x speedup (`BUG-054`)."""
    arr = ensure_stereo_f32(audio)
    if len(arr) == 0 or not stages:
        return arr, 0.0, {"render_ms": 0.0, "wasm_nonfinite_samples": 0}

    norm_stages: list[tuple[str, Mapping[str, Any] | None, str | None, Mapping[str, np.ndarray] | None]] = []
    for st in stages:
        cid = str(st[0])
        knobs = st[1] if len(st) > 1 else None
        sha = str(st[2]).strip() if (len(st) > 2 and st[2]) else None
        kcurves = st[3] if (len(st) > 3 and isinstance(st[3], Mapping)) else None
        norm_stages.append((cid, knobs, sha, kcurves))

    resolved: list[tuple[WasmFxCartridge, Mapping[str, Any] | None, Mapping[str, np.ndarray] | None]] = [
        (resolve_fx_cartridge(cid, search_dirs=search_dirs, expected_sha256=sha), knobs, kcurves)
        for cid, knobs, sha, kcurves in norm_stages
    ]
    work_sr = resolved[0][0].sample_rate
    # Fallback cleanly if mixed sample rates exist in a chain
    if any(c.sample_rate != work_sr for c, _, _ in resolved):
        cur = arr
        tot_tail = 0.0
        last_m: dict[str, Any] = {}
        for cid, knobs, sha, kcurves in norm_stages:
            cur, t_s, last_m = process_wasm_fx_chain(
                cur, sample_rate, [(cid, knobs, sha, kcurves)], extend_tail=extend_tail, search_dirs=search_dirs
            )
            tot_tail += t_s
        return cur, tot_tail, last_m

    in_buf = resample_linear(arr, sample_rate, work_sr) if sample_rate != work_sr else arr
    in_buf = np.ascontiguousarray(in_buf, dtype=np.float32)

    max_default_tail = max((c.default_tail_sec for c, _, _ in resolved), default=0.0)
    sum_default_tail = sum(c.default_tail_sec for c, _, _ in resolved)
    tail_sec = max_default_tail if extend_tail else 0.0
    tail_frames = int(round(tail_sec * work_sr))
    total_out_frames = len(in_buf) + tail_frames

    # Fast bit-exact active-span trim: causal zero-state WASM FX produces exact 0.0 before first active sample,
    # and decays smoothly within `post_ring_frames` after the last active sample!
    span = _active_audio_span(in_buf)
    if span is None:
        out_zero = np.zeros((total_out_frames, 2), dtype=np.float32)
        if work_sr != sample_rate:
            out_zero = resample_linear(out_zero, work_sr, sample_rate)
        return out_zero.astype(np.float32), float(tail_sec), {
            "cartridge_id": resolved[-1][0].id,
            "render_ms": 0.0,
            "peak_abs": 0.0,
            "wasm_nonfinite_samples": 0,
            "warm_hit": True,
            "trimmed_silent": True,
        }

    first_f, last_f = span

    def _build_stage_slot_changes(
        cart: WasmFxCartridge,
        kcurves: Mapping[str, np.ndarray] | None,
        start_frame: int,
        end_frame: int,
    ) -> list[list[Any]]:
        if not kcurves:
            return []
        changes: list[list[Any]] = []
        knob_by_id = {k.id: k for k in cart.knobs}
        step_f = 64  # 1.33 ms @ 48 kHz — zipper-free & compact
        span_len = max(1, end_frame - start_frame)
        for kid, raw_arr in kcurves.items():
            kdef = knob_by_id.get(str(kid))
            if kdef is None or raw_arr is None or len(raw_arr) == 0:
                continue
            curve = np.asarray(raw_arr, dtype=np.float64)
            if sample_rate != work_sr and len(curve) > 1:
                src_x = np.linspace(0.0, 1.0, len(curve), dtype=np.float64)
                dst_n = max(1, int(round(len(curve) * (work_sr / float(sample_rate)))))
                curve = np.interp(np.linspace(0.0, 1.0, dst_n, dtype=np.float64), src_x, curve)
            last_v: float | None = None
            for rel_f in range(0, span_len, step_f):
                abs_f = min(len(curve) - 1, start_frame + rel_f)
                v = kdef.clamp_value(float(curve[abs_f]))
                if last_v is None or abs(v - last_v) > 1e-5:
                    changes.append([rel_f, int(kdef.slot), float(v)])
                    last_v = v
        changes.sort(key=lambda c: c[0])
        return changes

    def _run_span(end_frame: int) -> tuple[np.ndarray, dict[str, Any]]:
        slice_in_end = min(len(in_buf), end_frame)
        slice_tail = max(0, end_frame - slice_in_end)
        sub_in = np.ascontiguousarray(in_buf[first_f:slice_in_end], dtype=np.float32)
        chain_specs = []
        for cart, knobs, kcurves in resolved:
            sp: dict[str, Any] = {
                "wasm_path": str(cart.wasm_path),
                "in_channels": cart.in_channels,
                "out_channels": cart.out_channels,
                "in_l_slot": cart.in_l_slot,
                "in_r_slot": cart.in_r_slot,
                "state_bytes": cart.state_bytes,
                "slot_count": cart.slot_count,
                "slot_types": list(cart.slot_types),
                "init_slots": cart.build_init_slots(knobs),
            }
            sc = _build_stage_slot_changes(cart, kcurves, first_f, end_frame)
            if sc:
                sp["slot_changes"] = sc
            chain_specs.append(sp)
        with tempfile.TemporaryDirectory(prefix="ss-wasm-fx-", dir=_fast_ipc_temp_root()) as td:
            in_path = Path(td) / "in.f32"
            out_path = Path(td) / "out.f32"
            sub_in.tofile(in_path)
            job: dict[str, Any] = {
                "mode": "audio_fx",
                "input_pcm_path": str(in_path),
                "output_pcm_path": str(out_path),
                "sample_rate": work_sr,
                "tail_frames": slice_tail,
                "chain": chain_specs,
            }
            w_res = _FX_WORKER.run_job(job)
            out_flat = np.fromfile(out_path, dtype=np.float32)
            return out_flat.reshape(-1, 2), w_res

    # Never truncate feedback delays / tape loops (`BUG-062`); for other FX keep fast
    # ring-out headroom and automatically extend to `total_out_frames` if the tail is still audible!
    has_feedback_delay = any(c.category == "delay" for c, _, _ in resolved)
    if has_feedback_delay:
        active_end = total_out_frames
    else:
        ring_pad_sec = max(8.0, sum_default_tail * 3.0)
        ring_pad_frames = int(round(ring_pad_sec * work_sr))
        active_end = min(total_out_frames, last_f + ring_pad_frames)

    sub_out, res = _run_span(active_end)
    if active_end < total_out_frames and len(sub_out) > 0:
        tail_chk_n = min(len(sub_out), work_sr)
        if float(np.max(np.abs(sub_out[-tail_chk_n:]))) > 1e-4:
            sub_out, res = _run_span(total_out_frames)

    if first_f == 0 and len(sub_out) == total_out_frames:
        out_stereo = sub_out
    else:
        out_stereo = np.zeros((total_out_frames, 2), dtype=np.float32)
        copy_n = min(len(sub_out), total_out_frames - first_f)
        if copy_n > 0:
            out_stereo[first_f : first_f + copy_n] = sub_out[:copy_n]

    if work_sr != sample_rate:
        out_stereo = resample_linear(out_stereo, work_sr, sample_rate)

    metrics = {
        "cartridge_id": resolved[-1][0].id,
        "render_ms": float(res.get("render_ms", 0.0)),
        "peak_abs": float(res.get("peak_abs", 0.0)),
        "wasm_nonfinite_samples": int(res.get("wasm_nonfinite_samples", 0)),
        "warm_hit": bool(res.get("warm_hit", False)),
    }
    return out_stereo.astype(np.float32), float(tail_sec), metrics


def process_wasm_fx(
    audio: np.ndarray,
    sample_rate: int,
    cartridge_id: str,
    *,
    knobs: Mapping[str, Any] | None = None,
    extend_tail: bool = True,
    search_dirs: Sequence[Path | str] | None = None,
) -> tuple[np.ndarray, float, dict[str, Any]]:
    """Process stereo float32 audio through a sandboxed Gestate WASM FX cartridge (`SPEC-033`).

    Returns `(processed_stereo_f32, added_tail_sec, metrics_dict)`.
    """
    return process_wasm_fx_chain(
        audio,
        sample_rate,
        [(cartridge_id, knobs)],
        extend_tail=extend_tail,
        search_dirs=search_dirs,
    )
