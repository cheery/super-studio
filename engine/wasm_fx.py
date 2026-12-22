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
    MAX_STATE_BYTES,
    UnsafeWasmImportError,
    WasmCartridgeError,
    validate_wasm_imports,
)

FX_CARTRIDGE_FORMAT_VERSION = "super-studio-wasm-fx/v1"
WASM_FX_ABI_GESTATE_V1 = "gestate-fx-block-v1"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WASM_FX_DIRS: tuple[Path, ...] = (
    REPO_ROOT / "models" / "wasm_fx",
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
    source_path: Path | None = None

    def default_knob_values(self) -> dict[str, float]:
        return {k.id: float(k.default) for k in self.knobs}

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
            "has_source": self.source_path is not None and self.source_path.is_file(),
        }


# ---------------------------------------------------------------------------
# Loading, Validation & Discovery
# ---------------------------------------------------------------------------


def load_fx_cartridge(path: Path | str) -> WasmFxCartridge:
    """Load and security-validate a `super-studio-wasm-fx/v1` cartridge directory or `cartridge.json`."""
    p = Path(path).expanduser().resolve()
    manifest_path = p if p.is_file() else (p / "cartridge.json")
    if not manifest_path.is_file():
        raise WasmCartridgeError(f"FX cartridge manifest not found: {manifest_path}")
    cart_dir = manifest_path.parent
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
    if not _SAFE_ID_RE.match(cid):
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
    return WasmFxCartridge(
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
        source_path=src_cand if src_cand.is_file() else None,
    )


def discover_fx_cartridges(search_dirs: Sequence[Path | str] | None = None) -> list[WasmFxCartridge]:
    """Scan configured FX cartridge directories and return validated `WasmFxCartridge`s sorted by ID."""
    dirs = [Path(d).expanduser() for d in (search_dirs if search_dirs is not None else DEFAULT_WASM_FX_DIRS)]
    by_id: dict[str, WasmFxCartridge] = {}
    for root in dirs:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            mf = child / "cartridge.json"
            if not mf.is_file():
                continue
            try:
                cart = load_fx_cartridge(child)
                by_id.setdefault(cart.id, cart)
            except WasmCartridgeError:
                continue
    return [by_id[k] for k in sorted(by_id.keys())]


def resolve_fx_cartridge(
    cartridge_id: str,
    search_dirs: Sequence[Path | str] | None = None,
) -> WasmFxCartridge:
    """Resolve a `WasmFxCartridge` by ID or direct directory path."""
    raw = str(cartridge_id or "").strip()
    if not raw:
        raise WasmCartridgeError("FX cartridge_id must not be empty")
    cand_path = Path(raw).expanduser()
    if cand_path.exists():
        return load_fx_cartridge(cand_path)
    for c in discover_fx_cartridges(search_dirs):
        if c.id == raw:
            return c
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


_FX_WORKER = _WasmFxWorkerClient()
atexit.register(_FX_WORKER.close)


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
    arr = ensure_stereo_f32(audio)
    if len(arr) == 0:
        return arr, 0.0, {"render_ms": 0.0, "wasm_nonfinite_samples": 0}

    cart = resolve_fx_cartridge(cartridge_id, search_dirs=search_dirs)
    work_sr = cart.sample_rate
    in_buf = resample_linear(arr, sample_rate, work_sr) if sample_rate != work_sr else arr
    in_buf = np.ascontiguousarray(in_buf, dtype=np.float32)

    tail_sec = cart.default_tail_sec if extend_tail else 0.0
    tail_frames = int(round(tail_sec * work_sr))
    init_slots = cart.build_init_slots(knobs)

    with tempfile.TemporaryDirectory(prefix="ss-wasm-fx-") as td:
        in_path = Path(td) / "in.f32"
        out_path = Path(td) / "out.f32"
        in_buf.tofile(in_path)
        job = {
            "mode": "audio_fx",
            "wasm_path": str(cart.wasm_path),
            "input_pcm_path": str(in_path),
            "output_pcm_path": str(out_path),
            "sample_rate": work_sr,
            "in_channels": cart.in_channels,
            "out_channels": cart.out_channels,
            "in_l_slot": cart.in_l_slot,
            "in_r_slot": cart.in_r_slot,
            "state_bytes": cart.state_bytes,
            "slot_count": cart.slot_count,
            "slot_types": list(cart.slot_types),
            "init_slots": init_slots,
            "tail_frames": tail_frames,
        }
        res = _FX_WORKER.run_job(job)
        out_flat = np.fromfile(out_path, dtype=np.float32)
        out_stereo = out_flat.reshape(-1, 2)

    if work_sr != sample_rate:
        out_stereo = resample_linear(out_stereo, work_sr, sample_rate)

    metrics = {
        "cartridge_id": cart.id,
        "render_ms": float(res.get("render_ms", 0.0)),
        "peak_abs": float(res.get("peak_abs", 0.0)),
        "wasm_nonfinite_samples": int(res.get("wasm_nonfinite_samples", 0)),
        "warm_hit": bool(res.get("warm_hit", False)),
    }
    return out_stereo.astype(np.float32), float(tail_sec), metrics
