"""Portable WASM Synth Cartridge Manifest, Security Validator & Named Gesture Binder (`WRK-014`).

Implements `specs/013-wasm-gesture-synth-cartridges.md` (`super-studio-wasm-cartridge/v1`):
  - Pure Python + NumPy (zero `torch`, `wasmtime`, or UI imports).
  - Pure-Python LEB128 WASM binary import inspector rejecting disallowed host imports
    (`UnsafeWasmImportError`) BEFORE any WebAssembly engine instantiates the binary.
  - Forward-compatible named channel binding (`gesture.<name>`, `derived.<name>`, `knob.<id>`)
    with linear/exponential range mapping, optional-channel defaults, and strict
    `GestureCompatibilityError` for missing required channels.
  - Polyphonic `voice_bank` scheduler matching Gestate's `online-worklet.js` longest-released-first
    voice allocator (`gateAt`, `offAt`, `key`, `vel`) for synths and drum kits!
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Mapping, Sequence
import zipfile

import numpy as np

from .gesture_schema import GESTURE_CHANNEL_NAMES, GestureStream, ScoreNote, midi_to_hz

CARTRIDGE_FORMAT_VERSION = "super-studio-wasm-cartridge/v1"
WASM_ABI_GESTATE_V1 = "gestate-render-block-v1"
ALLOWED_WASM_IMPORTS: frozenset[str] = frozenset(
    {"exp", "log", "sin", "cos", "pow", "fmax", "fmin", "floor", "sqrt"}
)
MAX_WASM_BYTES = 16 * 1024 * 1024  # 16 MB binary cap
MAX_STATE_BYTES = 16 * 1024 * 1024  # 16 MB state cap
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,31}(?:/[A-Za-z0-9][A-Za-z0-9_.\-]{0,63})?$")


def is_safe_cartridge_id(cid: str) -> bool:
    s = str(cid or "").strip()
    if not s or ".." in s or "\\" in s:
        return False
    return bool(_SAFE_ID_RE.match(s))


def parse_cartridge_tags(raw_tags: Any) -> tuple[str, ...]:
    """Normalize optional `tags[]` from a WASM synth or FX manifest (`SPEC-053`)."""
    if not isinstance(raw_tags, (list, tuple)):
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        t = str(item or "").strip().lower()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t[:32])
        if len(out) >= 16:
            break
    return tuple(out)


class WasmCartridgeError(ValueError):
    """Base error for malformed or unreadable WASM cartridges."""


class UnsafeWasmImportError(WasmCartridgeError):
    """Raised when a `.wasm` binary requests a host import outside `ALLOWED_WASM_IMPORTS`."""


class GestureCompatibilityError(WasmCartridgeError):
    """Raised when a cartridge requires a gesture channel not provided by the GestureStream."""


@dataclass(frozen=True)
class GestureBinding:
    slot: int
    source: str
    default: float = 0.0
    min_val: float | None = None
    max_val: float | None = None
    scale: float = 1.0
    offset: float = 0.0
    curve: str = "linear"
    optional: bool = False

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "slot": int(self.slot),
            "source": str(self.source),
            "default": float(self.default),
        }
        if self.min_val is not None:
            d["min"] = float(self.min_val)
        if self.max_val is not None:
            d["max"] = float(self.max_val)
        if abs(self.scale - 1.0) > 1e-12:
            d["scale"] = float(self.scale)
        if abs(self.offset) > 1e-12:
            d["offset"] = float(self.offset)
        if self.curve != "linear":
            d["curve"] = str(self.curve)
        if self.optional:
            d["optional"] = True
        return d


@dataclass(frozen=True)
class CartridgeKnob:
    slot: int
    id: str
    label: str
    default: float
    min_val: float = 0.0
    max_val: float = 1.0
    step: float = 0.01
    curve: str = "linear"
    value_type: str = "Float"  # "Float" | "Int"

    def clamp_value(self, raw: float | int) -> float:
        v = max(float(self.min_val), min(float(self.max_val), float(raw)))
        if self.value_type == "Int":
            return float(int(round(v)))
        return v

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": int(self.slot),
            "id": str(self.id),
            "label": str(self.label),
            "default": float(self.default),
            "min": float(self.min_val),
            "max": float(self.max_val),
            "step": float(self.step),
            "curve": str(self.curve),
            "type": str(self.value_type),
        }


@dataclass(frozen=True)
class CartridgePreset:
    id: str
    label: str
    knobs: dict[str, float]
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": str(self.id),
            "label": str(self.label),
            "knobs": {str(k): float(v) for k, v in self.knobs.items()},
        }
        if self.description:
            d["description"] = str(self.description)
        return d


def parse_cartridge_presets(
    raw_presets: Any,
    knobs: Sequence[CartridgeKnob],
) -> tuple[CartridgePreset, ...]:
    """Parse optional `presets[]` from a WASM synth or FX manifest (`SPEC-043`)."""
    if not isinstance(raw_presets, list):
        return ()
    knob_by_id = {k.id: k for k in knobs}
    out: list[CartridgePreset] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_presets):
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or f"preset_{idx + 1}").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        label = str(item.get("label") or pid).strip() or pid
        raw_k = item.get("knobs")
        resolved: dict[str, float] = {}
        if isinstance(raw_k, dict):
            for kid, val in raw_k.items():
                spec = knob_by_id.get(str(kid))
                if spec is not None:
                    try:
                        resolved[spec.id] = spec.clamp_value(float(val))
                    except (TypeError, ValueError):
                        pass
        out.append(
            CartridgePreset(
                id=pid,
                label=label,
                knobs=resolved,
                description=str(item.get("description") or "").strip(),
            )
        )
    return tuple(out)


@dataclass(frozen=True)
class WasmCartridge:
    id: str
    name: str
    author: str
    license: str
    version: str
    default_gesture_style: str
    default_tail_sec: float
    cartridge_dir: Path
    manifest_path: Path
    wasm_path: Path
    wasm_sha256: str
    manifest_sha256: str
    abi: str
    sample_rate: int
    channels: int
    state_bytes: int
    slot_count: int
    slot_types: tuple[str, ...]
    imports: tuple[str, ...]
    gesture_bindings: tuple[GestureBinding, ...] = ()
    knobs: tuple[CartridgeKnob, ...] = ()
    presets: tuple[CartridgePreset, ...] = ()
    polyphony_mode: str = "monophonic"  # "monophonic" | "voice_bank"
    polyphony_banks: dict[str, tuple[tuple[int, ...], ...]] = field(default_factory=dict)
    drum_map: dict[int, str] = field(default_factory=dict)
    family: str = ""
    tags: tuple[str, ...] = ()
    description: str = ""
    playing_tips: str = ""
    source_path: Path | None = None

    def default_knob_values(self) -> dict[str, float]:
        return {k.id: float(k.default) for k in self.knobs}

    def resolve_preset(self, preset_id: str) -> CartridgePreset | None:
        key = str(preset_id or "").strip().lower()
        for p in self.presets:
            if p.id.lower() == key or p.label.lower() == key:
                return p
        return None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "author": self.author,
            "version": self.version,
            "family": self.family,
            "tags": list(self.tags),
            "description": self.description,
            "playing_tips": self.playing_tips,
            "default_gesture_style": self.default_gesture_style,
            "default_tail_sec": self.default_tail_sec,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "slot_count": self.slot_count,
            "polyphony_mode": self.polyphony_mode,
            "wasm_sha256": self.wasm_sha256,
            "manifest_sha256": self.manifest_sha256,
            "knobs": [k.to_dict() for k in self.knobs],
            "presets": [p.to_dict() for p in self.presets],
            "drum_map": {str(k): v for k, v in sorted(self.drum_map.items())},
            "wasm_url": f"/api/wasm-cartridges/{self.id}/module.wasm",
            "has_source": self.source_path is not None and self.source_path.is_file(),
        }


# ---------------------------------------------------------------------------
# Pure-Python WASM Binary Import Inspector (Zero External Dependencies)
# ---------------------------------------------------------------------------


def _read_leb128(data: bytes, offset: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        if offset >= len(data):
            raise WasmCartridgeError("Truncated LEB128 in WASM binary")
        b = data[offset]
        offset += 1
        val |= (b & 0x7F) << shift
        shift += 7
        if (b & 0x80) == 0:
            return val, offset
        if shift > 35:
            raise WasmCartridgeError("Overflow in LEB128 while parsing WASM binary")


def _skip_limits(data: bytes, offset: int) -> int:
    if offset >= len(data):
        raise WasmCartridgeError("Truncated limits in WASM binary")
    flags = data[offset]
    _, offset = _read_leb128(data, offset + 1)
    if flags & 1:
        _, offset = _read_leb128(data, offset)
    return offset


def parse_wasm_imports(wasm_bytes: bytes) -> list[tuple[str, str]]:
    """Parse the WASM import section and return `[(module, name), ...]` pairs."""
    if len(wasm_bytes) < 8 or wasm_bytes[:4] != b"\x00asm":
        raise WasmCartridgeError("Not a valid WebAssembly binary (missing \\0asm header)")
    if len(wasm_bytes) > MAX_WASM_BYTES:
        raise WasmCartridgeError(f"WASM binary exceeds safety limit ({len(wasm_bytes)} > {MAX_WASM_BYTES} bytes)")
    at = 8
    found: list[tuple[str, str]] = []
    n_bytes = len(wasm_bytes)
    while at < n_bytes:
        section_id = wasm_bytes[at]
        sec_size, at = _read_leb128(wasm_bytes, at + 1)
        sec_end = at + sec_size
        if sec_end > n_bytes:
            raise WasmCartridgeError("Truncated section in WASM binary")
        if section_id == 2:  # Import section
            count, at = _read_leb128(wasm_bytes, at)
            for _ in range(count):
                mod_len, at = _read_leb128(wasm_bytes, at)
                mod = wasm_bytes[at : at + mod_len].decode("utf-8", errors="replace")
                at += mod_len
                name_len, at = _read_leb128(wasm_bytes, at)
                name = wasm_bytes[at : at + name_len].decode("utf-8", errors="replace")
                at += name_len
                if at >= sec_end:
                    raise WasmCartridgeError("Truncated import descriptor in WASM binary")
                desc = wasm_bytes[at]
                at += 1
                if desc == 0:  # func
                    _, at = _read_leb128(wasm_bytes, at)
                elif desc == 1:  # table
                    at += 1
                    at = _skip_limits(wasm_bytes, at)
                elif desc == 2:  # memory
                    at = _skip_limits(wasm_bytes, at)
                elif desc == 3:  # global
                    at += 2
                else:
                    raise WasmCartridgeError(f"Unsupported WASM import descriptor {desc}")
                found.append((mod, name))
        at = sec_end
    return found


def validate_wasm_imports(
    wasm_bytes: bytes,
    declared_imports: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """Validate that EVERY declared & binary import belongs strictly to `env.<ALLOWED_WASM_IMPORTS>`."""
    if declared_imports is not None:
        for raw in declared_imports:
            name = str(raw).strip()
            if name not in ALLOWED_WASM_IMPORTS:
                raise UnsafeWasmImportError(
                    f"Disallowed WASM import declared in manifest: {name!r} "
                    f"(allowed: {sorted(ALLOWED_WASM_IMPORTS)})"
                )
    pairs = parse_wasm_imports(wasm_bytes)
    names: list[str] = []
    for mod, name in pairs:
        if mod != "env" or name not in ALLOWED_WASM_IMPORTS:
            raise UnsafeWasmImportError(
                f"Disallowed WASM binary import `{mod}.{name}` "
                f"(only pure math `env.{{{', '.join(sorted(ALLOWED_WASM_IMPORTS))}}}` allowed)"
            )
        if name not in names:
            names.append(name)
    return tuple(names)


# ---------------------------------------------------------------------------
# Cartridge Loading, Discovery & Safe `.sswasm.zip` Import
# ---------------------------------------------------------------------------


_PROJECT_WASM_ROOT: Path | None = None


def set_project_wasm_search_root(root: Path | str | None) -> None:
    """Pin an optional project-local `project/wasm/` directory ahead of global WASM cartridge roots (`SPEC-042`)."""
    global _PROJECT_WASM_ROOT
    _PROJECT_WASM_ROOT = Path(root).expanduser().resolve() if root is not None else None


def default_wasm_search_roots() -> list[Path]:
    """Default search roots for WASM cartridges: optional project-local `wasm/`, `<repo>/models/wasm/`, and `~/super-studio-models/wasm/`."""
    repo_root = Path(__file__).resolve().parent.parent
    roots: list[Path] = []
    if _PROJECT_WASM_ROOT is not None:
        roots.append(_PROJECT_WASM_ROOT)
    roots.extend([
        repo_root / "models" / "wasm",
        Path.home() / "super-studio-models" / "wasm",
    ])
    return roots


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_CARTRIDGE_CACHE_LOCK = threading.Lock()
_CARTRIDGE_CACHE: dict[tuple[str, bool], tuple[tuple[int, int, int, int], WasmCartridge]] = {}


def load_cartridge(path_or_dir: Path | str, *, verify_sha: bool = True) -> WasmCartridge:
    """Load and security-validate a `super-studio-wasm-cartridge/v1` directory or `cartridge.json`."""
    p = Path(path_or_dir).expanduser().resolve()
    if p.is_dir():
        manifest_path = p / "cartridge.json"
        cart_dir = p
    elif p.is_file() and p.name == "cartridge.json":
        manifest_path = p
        cart_dir = p.parent
    else:
        raise WasmCartridgeError(f"Expected cartridge directory or cartridge.json, got: {p}")

    if not manifest_path.is_file():
        raise WasmCartridgeError(f"Cartridge manifest missing: {manifest_path}")

    cache_key = (str(manifest_path), bool(verify_sha))
    try:
        m_st = manifest_path.stat()
    except OSError as exc:
        raise WasmCartridgeError(f"Cartridge manifest missing: {manifest_path}") from exc
    with _CARTRIDGE_CACHE_LOCK:
        hit = _CARTRIDGE_CACHE.get(cache_key)
    if hit is not None:
        sig_cached, cart_cached = hit
        try:
            w_st = cart_cached.wasm_path.stat()
            if sig_cached == (m_st.st_mtime_ns, m_st.st_size, w_st.st_mtime_ns, w_st.st_size):
                return cart_cached
        except OSError:
            pass

    raw_manifest = manifest_path.read_bytes()
    manifest_sha = _sha256_bytes(raw_manifest)
    try:
        doc = json.loads(raw_manifest.decode("utf-8"))
    except Exception as exc:
        raise WasmCartridgeError(f"Invalid JSON in {manifest_path}: {exc}") from exc

    if not isinstance(doc, dict):
        raise WasmCartridgeError("Cartridge manifest root must be a JSON object")
    if doc.get("format") != CARTRIDGE_FORMAT_VERSION:
        raise WasmCartridgeError(
            f"Unsupported cartridge format {doc.get('format')!r} (expected {CARTRIDGE_FORMAT_VERSION!r})"
        )

    cid = str(doc.get("id") or cart_dir.name).strip()
    if not is_safe_cartridge_id(cid):
        raise WasmCartridgeError(f"Invalid cartridge id {cid!r}")

    wasm_sec = doc.get("wasm")
    if not isinstance(wasm_sec, dict):
        raise WasmCartridgeError("Manifest missing `wasm` object")
    wasm_rel = str(wasm_sec.get("file", "synth.wasm")).strip()
    if not wasm_rel or "/" in wasm_rel or "\\" in wasm_rel or ".." in wasm_rel:
        raise WasmCartridgeError(f"Unsafe wasm filename {wasm_rel!r}")
    wasm_path = (cart_dir / wasm_rel).resolve()
    if wasm_path.parent != cart_dir or not wasm_path.is_file():
        raise WasmCartridgeError(f"Cartridge WASM binary missing: {wasm_path}")

    wasm_bytes = wasm_path.read_bytes()
    actual_sha = _sha256_bytes(wasm_bytes)
    declared_sha = str(wasm_sec.get("sha256") or "").strip().lower()
    if verify_sha and declared_sha and declared_sha != actual_sha:
        raise WasmCartridgeError(
            f"WASM SHA-256 mismatch for `{cid}`: manifest={declared_sha[:12]} != actual={actual_sha[:12]}"
        )

    declared_imports = wasm_sec.get("imports")
    if declared_imports is not None and not isinstance(declared_imports, list):
        raise WasmCartridgeError("`wasm.imports` must be a list")
    binary_imports = validate_wasm_imports(wasm_bytes, declared_imports)

    abi = str(wasm_sec.get("abi", WASM_ABI_GESTATE_V1))
    if abi != WASM_ABI_GESTATE_V1:
        raise WasmCartridgeError(f"Unsupported WASM ABI {abi!r} (expected {WASM_ABI_GESTATE_V1!r})")

    sample_rate = int(wasm_sec.get("sample_rate", 48000))
    channels = int(wasm_sec.get("channels", 1))
    state_bytes = int(wasm_sec.get("state_bytes", 4096))
    slot_count = max(1, int(wasm_sec.get("slot_count", 1)))
    if sample_rate <= 0 or channels not in (1, 2):
        raise WasmCartridgeError(f"Invalid sample_rate={sample_rate} or channels={channels}")
    if state_bytes < 0 or state_bytes > MAX_STATE_BYTES:
        raise WasmCartridgeError(f"Unsafe state_bytes={state_bytes}")

    raw_slot_types = wasm_sec.get("slot_types")
    if isinstance(raw_slot_types, list) and len(raw_slot_types) >= slot_count:
        slot_types = tuple("Int" if str(t) == "Int" else "Float" for t in raw_slot_types[:slot_count])
    elif isinstance(raw_slot_types, list) and raw_slot_types:
        padded = list(raw_slot_types) + ["Float"] * (slot_count - len(raw_slot_types))
        slot_types = tuple("Int" if str(t) == "Int" else "Float" for t in padded)
    else:
        slot_types = tuple(["Float"] * slot_count)

    # Gesture bindings
    bindings: list[GestureBinding] = []
    for raw_b in doc.get("gesture_bindings") or ():
        if not isinstance(raw_b, dict):
            raise WasmCartridgeError("Each gesture_binding must be an object")
        slot = int(raw_b["slot"])
        if slot < 0 or slot >= slot_count:
            raise WasmCartridgeError(f"Gesture binding slot {slot} out of range [0, {slot_count})")
        bindings.append(
            GestureBinding(
                slot=slot,
                source=str(raw_b["source"]).strip(),
                default=float(raw_b.get("default", 0.0)),
                min_val=float(raw_b["min"]) if raw_b.get("min") is not None else None,
                max_val=float(raw_b["max"]) if raw_b.get("max") is not None else None,
                scale=float(raw_b.get("scale", 1.0)),
                offset=float(raw_b.get("offset", 0.0)),
                curve=str(raw_b.get("curve", "linear")).strip().lower(),
                optional=bool(raw_b.get("optional", False)),
            )
        )

    # User knobs
    knobs: list[CartridgeKnob] = []
    seen_knob_ids: set[str] = set()
    for raw_k in doc.get("knobs") or ():
        if not isinstance(raw_k, dict):
            raise WasmCartridgeError("Each knob must be an object")
        slot = int(raw_k["slot"])
        if slot < 0 or slot >= slot_count:
            raise WasmCartridgeError(f"Knob slot {slot} out of range [0, {slot_count})")
        kid = str(raw_k["id"]).strip()
        if not kid or kid in seen_knob_ids:
            raise WasmCartridgeError(f"Duplicate or empty knob id {kid!r}")
        seen_knob_ids.add(kid)
        vtype = "Int" if str(raw_k.get("type", slot_types[slot])) == "Int" else "Float"
        knobs.append(
            CartridgeKnob(
                slot=slot,
                id=kid,
                label=str(raw_k.get("label") or kid),
                default=float(raw_k.get("default", 0.5)),
                min_val=float(raw_k.get("min", 0.0)),
                max_val=float(raw_k.get("max", 1.0)),
                step=float(raw_k.get("step", 1.0 if vtype == "Int" else 0.01)),
                curve=str(raw_k.get("curve", "linear")).strip().lower(),
                value_type=vtype,
            )
        )

    # Polyphony
    poly = doc.get("polyphony") or {}
    poly_mode = str(poly.get("mode", "monophonic")).strip().lower()
    if poly_mode not in ("monophonic", "voice_bank"):
        raise WasmCartridgeError(f"Unsupported polyphony mode {poly_mode!r}")
    banks_out: dict[str, tuple[tuple[int, ...], ...]] = {}
    raw_banks = poly.get("banks") or {}
    if isinstance(raw_banks, dict):
        for bname, rows in raw_banks.items():
            parsed_rows: list[tuple[int, ...]] = []
            for row in rows or ():
                slots_row = tuple(int(s) for s in row)
                for s in slots_row:
                    if s < 0 or s >= slot_count:
                        raise WasmCartridgeError(f"Bank `{bname}` slot {s} out of range [0, {slot_count})")
                parsed_rows.append(slots_row)
            if parsed_rows:
                banks_out[str(bname)] = tuple(parsed_rows)

    drum_map: dict[int, str] = {}
    raw_dm = doc.get("drum_map") or {}
    if isinstance(raw_dm, dict):
        for k, v in raw_dm.items():
            try:
                drum_map[int(k)] = str(v)
            except Exception:
                pass

    src_ges = cart_dir / "source.ges"
    cart_obj = WasmCartridge(
        id=cid,
        name=str(doc.get("name") or cid),
        author=str(doc.get("author") or "unknown"),
        license=str(doc.get("license") or ""),
        version=str(doc.get("version") or "1.0.0"),
        default_gesture_style=str(doc.get("default_gesture_style") or "bowed_strings"),
        default_tail_sec=max(0.0, float(doc.get("default_tail_sec", 1.2))),
        cartridge_dir=cart_dir,
        manifest_path=manifest_path,
        wasm_path=wasm_path,
        wasm_sha256=actual_sha,
        manifest_sha256=manifest_sha,
        abi=abi,
        sample_rate=sample_rate,
        channels=channels,
        state_bytes=state_bytes,
        slot_count=slot_count,
        slot_types=slot_types,
        imports=tuple(sorted(set(binary_imports) | set(str(x) for x in (declared_imports or ())))),
        gesture_bindings=tuple(bindings),
        knobs=tuple(knobs),
        presets=parse_cartridge_presets(doc.get("presets"), knobs),
        polyphony_mode=poly_mode,
        polyphony_banks=banks_out,
        drum_map=drum_map,
        family=str(doc.get("family") or "").strip().lower(),
        tags=parse_cartridge_tags(doc.get("tags")),
        description=str(doc.get("description") or "").strip(),
        playing_tips=str(doc.get("playing_tips") or "").strip(),
        source_path=src_ges if src_ges.is_file() else None,
    )
    try:
        w_st2 = wasm_path.stat()
        with _CARTRIDGE_CACHE_LOCK:
            if len(_CARTRIDGE_CACHE) >= 256:
                _CARTRIDGE_CACHE.clear()
            _CARTRIDGE_CACHE[cache_key] = ((m_st.st_mtime_ns, m_st.st_size, w_st2.st_mtime_ns, w_st2.st_size), cart_obj)
    except OSError:
        pass
    return cart_obj


def _iter_cartridge_dirs(root: Path) -> list[Path]:
    """Find `<root>/<id>` and namespaced `<root>/<author>/<slug>` cartridge dirs."""
    out: list[Path] = []
    if not root.is_dir():
        return out
    for sub in sorted(root.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        if (sub / "cartridge.json").is_file():
            out.append(sub)
        else:
            for nested in sorted(sub.iterdir()):
                if nested.is_dir() and not nested.name.startswith(".") and (nested / "cartridge.json").is_file():
                    out.append(nested)
    return out


def discover_cartridges(search_roots: Sequence[Path | str] | None = None) -> list[WasmCartridge]:
    """Discover all valid WASM cartridges across search roots (deduplicated by `id`)."""
    roots = [Path(r).expanduser() for r in (search_roots if search_roots is not None else default_wasm_search_roots())]
    found: list[WasmCartridge] = []
    seen: set[str] = set()
    for root in roots:
        for sub in _iter_cartridge_dirs(root):
            try:
                cart = load_cartridge(sub)
            except Exception:
                continue
            if cart.id not in seen:
                seen.add(cart.id)
                found.append(cart)
    return found


def resolve_cartridge(
    ref: str,
    *,
    search_roots: Sequence[Path | str] | None = None,
    expected_sha256: str | None = None,
) -> WasmCartridge:
    """Resolve a cartridge by ID, directory path, or `cartridge.json` path (with optional `sha256` collision pinning)."""
    cleaned = str(ref or "").strip()
    want_sha = str(expected_sha256 or "").strip().lower()
    if cleaned:
        p = Path(cleaned).expanduser()
        if p.exists():
            return load_cartridge(p)
        roots = [Path(r).expanduser() for r in (search_roots if search_roots is not None else default_wasm_search_roots())]
        fallback_match: WasmCartridge | None = None
        # O(1) direct `<root>/<id>/cartridge.json` fast path avoids scanning all installed cartridges (`BUG-084`)
        if is_safe_cartridge_id(cleaned):
            for root in roots:
                direct = root / cleaned
                if (direct / "cartridge.json").is_file():
                    try:
                        cart = load_cartridge(direct)
                    except Exception:
                        continue
                    if cart.id == cleaned:
                        if not want_sha or cart.wasm_sha256.lower() == want_sha:
                            return cart
                        if fallback_match is None:
                            fallback_match = cart
        for root in roots:
            for sub in _iter_cartridge_dirs(root):
                try:
                    cart = load_cartridge(sub)
                except Exception:
                    continue
                if cart.id == cleaned or cart.name.lower() == cleaned.lower():
                    if not want_sha or cart.wasm_sha256.lower() == want_sha:
                        return cart
                    if fallback_match is None:
                        fallback_match = cart
        if fallback_match is not None:
            return fallback_match
        raise FileNotFoundError(
            f"WASM cartridge `{cleaned}` not found (searched: {[str(r) for r in (search_roots or default_wasm_search_roots())]})"
        )
    all_carts = discover_cartridges(search_roots)
    if all_carts:
        return all_carts[0]
    raise FileNotFoundError("No WASM cartridges installed in models/wasm/")


def import_sswasm_archive(
    archive_path: Path | str,
    dest_root: Path | str | None = None,
) -> WasmCartridge:
    """Safely unpack, validate, and install a `.sswasm.zip` (or `.zip`) cartridge archive."""
    src = Path(archive_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Cartridge archive not found: {src}")
    target_root = Path(dest_root).expanduser().resolve() if dest_root is not None else default_wasm_search_roots()[0]
    target_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(src, "r") as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        manifest_member = None
        for m in members:
            parts = Path(m.filename).parts
            if ".." in parts or m.filename.startswith(("/", "\\")):
                raise WasmCartridgeError(f"Unsafe archive member path: {m.filename!r}")
            if parts and parts[-1] == "cartridge.json":
                manifest_member = m
        if manifest_member is None:
            raise WasmCartridgeError("Archive does not contain cartridge.json")

        prefix_parts = Path(manifest_member.filename).parts[:-1]
        raw_manifest = zf.read(manifest_member)
        doc = json.loads(raw_manifest.decode("utf-8"))
        cid = str(doc.get("id") or src.stem.replace(".sswasm", "")).strip()
        if not is_safe_cartridge_id(cid):
            raise WasmCartridgeError(f"Invalid cartridge id {cid!r} in archive")

        staging = target_root / f".tmp_{cid.replace('/', '__')}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            allowed_files = {"cartridge.json", "source.ges", str((doc.get("wasm") or {}).get("file", "synth.wasm"))}
            for m in members:
                parts = Path(m.filename).parts
                if prefix_parts:
                    if parts[: len(prefix_parts)] != prefix_parts:
                        continue
                    rel_parts = parts[len(prefix_parts) :]
                else:
                    rel_parts = parts
                if len(rel_parts) != 1 or rel_parts[0] not in allowed_files:
                    continue
                if m.file_size > MAX_WASM_BYTES:
                    raise WasmCartridgeError(f"Archive member `{m.filename}` exceeds size cap")
                (staging / rel_parts[0]).write_bytes(zf.read(m))
            # Validate BEFORE committing to final directory!
            load_cartridge(staging)
            final_dir = (target_root / cid).resolve()
            final_dir.relative_to(target_root)
            final_dir.parent.mkdir(parents=True, exist_ok=True)
            if final_dir.exists():
                shutil.rmtree(final_dir)
            staging.rename(final_dir)
            return load_cartridge(final_dir)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise


# ---------------------------------------------------------------------------
# Forward-Compatible Named Channel Binding (Spec 013 §2)
# ---------------------------------------------------------------------------


def _apply_mapping(values: np.ndarray, binding: GestureBinding) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    if binding.curve == "exp" and binding.min_val is not None and binding.max_val is not None and binding.min_val > 0.0:
        norm = np.clip(arr * binding.scale + binding.offset, 0.0, 1.0)
        out = binding.min_val * ((binding.max_val / binding.min_val) ** norm)
    else:
        out = arr * binding.scale + binding.offset
        if binding.min_val is not None:
            out = np.maximum(out, binding.min_val)
        if binding.max_val is not None:
            out = np.minimum(out, binding.max_val)
    return out


def _resample_curve_to_blocks(
    curve_100hz: np.ndarray,
    rate_hz: float,
    block_mid_times: np.ndarray,
) -> np.ndarray:
    if len(curve_100hz) == 0:
        return np.zeros_like(block_mid_times, dtype=np.float64)
    src_t = np.arange(len(curve_100hz), dtype=np.float64) / max(1e-6, float(rate_hz))
    return np.interp(block_mid_times, src_t, np.asarray(curve_100hz, dtype=np.float64))


def bind_gesture_slots(
    cartridge: WasmCartridge,
    stream: GestureStream,
    *,
    knobs: Mapping[str, float] | None = None,
    knob_curves: Mapping[str, np.ndarray] | None = None,
    bpm: float = 120.0,
    duration_sec: float | None = None,
    block_frames: int = 64,
    extra_channels: Mapping[str, np.ndarray] | None = None,
    tuning: Any | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Map a 100 Hz `GestureStream` + user `knobs` into `[num_blocks, slot_count]` `f64` control frames.

    Returns `(slot_frames, missing_optional_channels)`.
    Raises `GestureCompatibilityError` if any required (`optional=False`) channel is missing.
    """
    dur = float(duration_sec) if duration_sec is not None else float(stream.duration_sec)
    total_frames = max(1, int(round(dur * cartridge.sample_rate)))
    n_blocks = max(1, int(math.ceil(total_frames / float(block_frames))))
    block_mid_times = (np.arange(n_blocks, dtype=np.float64) + 0.5) * (float(block_frames) / float(cartridge.sample_rate))

    # Build available gesture channel map (supports future v2/v3 channels cleanly!)
    ch_names = getattr(stream, "channel_names", GESTURE_CHANNEL_NAMES)
    curves = stream.curves
    ch_map: dict[str, np.ndarray] = {}
    for idx, ch_name in enumerate(ch_names):
        if idx < curves.shape[1]:
            ch_map[str(ch_name)] = curves[:, idx].astype(np.float64)
    if extra_channels:
        for k, v in extra_channels.items():
            ch_map[str(k)] = np.asarray(v, dtype=np.float64)

    # Derived continuous channels at 100 Hz (and exact block times for time/beat)
    nom_midi = stream.nominal_midi.astype(np.float64)
    pitch_dev = ch_map.get("pitch_dev_cents", np.zeros_like(nom_midi))
    if tuning is not None and not getattr(tuning, "is_12tet", True):
        base_hz = np.array([float(tuning.midi_to_hz(float(m))) for m in nom_midi], dtype=np.float64)
        f0_100hz = base_hz * np.power(2.0, pitch_dev / 1200.0)
    else:
        f0_100hz = np.asarray(midi_to_hz(nom_midi + pitch_dev / 100.0), dtype=np.float64)
    voicing_100hz = ch_map.get("voicing", np.zeros_like(nom_midi))
    gate_100hz = (voicing_100hz >= 0.25).astype(np.float64)

    derived_block_map: dict[str, np.ndarray] = {
        "f0_hz": _resample_curve_to_blocks(f0_100hz, stream.rate_hz, block_mid_times),
        "nominal_midi": _resample_curve_to_blocks(nom_midi, stream.rate_hz, block_mid_times),
        "gate": (_resample_curve_to_blocks(voicing_100hz, stream.rate_hz, block_mid_times) >= 0.25).astype(np.float64),
        "time_sec": block_mid_times,
        "beat": block_mid_times * (float(bpm) / 60.0),
    }
    _ = gate_100hz  # kept explicit for clarity

    # Merge knob defaults with user overrides
    knob_vals = cartridge.default_knob_values()
    if knobs:
        for kdef in cartridge.knobs:
            if kdef.id in knobs:
                knob_vals[kdef.id] = kdef.clamp_value(knobs[kdef.id])

    slot_frames = np.zeros((n_blocks, cartridge.slot_count), dtype=np.float64)
    # Pre-populate all declared knob slots
    for kdef in cartridge.knobs:
        slot_frames[:, kdef.slot] = knob_vals[kdef.id]

    missing_optional: list[str] = []
    for b in cartridge.gesture_bindings:
        src = b.source
        if src.startswith("gesture."):
            ch_name = src[len("gesture.") :]
            if ch_name in ch_map:
                raw_blk = _resample_curve_to_blocks(ch_map[ch_name], stream.rate_hz, block_mid_times)
                slot_frames[:, b.slot] = _apply_mapping(raw_blk, b)
            elif b.optional:
                slot_frames[:, b.slot] = float(b.default)
                if ch_name not in missing_optional:
                    missing_optional.append(ch_name)
            else:
                raise GestureCompatibilityError(
                    f"Required gesture channel '{ch_name}' (slot {b.slot} of `{cartridge.id}`) "
                    f"not provided by stream (available: {sorted(ch_map.keys())})"
                )
        elif src.startswith("derived."):
            d_name = src[len("derived.") :]
            if d_name in derived_block_map:
                slot_frames[:, b.slot] = _apply_mapping(derived_block_map[d_name], b)
            elif b.optional:
                slot_frames[:, b.slot] = float(b.default)
                if d_name not in missing_optional:
                    missing_optional.append(d_name)
            else:
                raise GestureCompatibilityError(
                    f"Required derived channel '{d_name}' (slot {b.slot} of `{cartridge.id}`) is unknown"
                )
        elif src.startswith("knob."):
            k_id = src[len("knob.") :]
            if k_id in knob_vals:
                raw_blk = np.full(n_blocks, knob_vals[k_id], dtype=np.float64)
                slot_frames[:, b.slot] = _apply_mapping(raw_blk, b)
            elif b.optional:
                slot_frames[:, b.slot] = float(b.default)
                if k_id not in missing_optional:
                    missing_optional.append(k_id)
            else:
                raise GestureCompatibilityError(
                    f"Required knob '{k_id}' (slot {b.slot} of `{cartridge.id}`) not declared"
                )
        else:
            raise GestureCompatibilityError(f"Unsupported binding source namespace: {src!r}")

    # Apply continuous per-block knob automation curves (`SPEC-055` / `WRK-062`)
    if knob_curves:
        for kdef in cartridge.knobs:
            raw_c = knob_curves.get(kdef.id)
            if raw_c is None or len(raw_c) == 0:
                continue
            arr = np.asarray(raw_c, dtype=np.float64)
            if len(arr) != n_blocks:
                src_x = np.linspace(0.0, 1.0, len(arr), dtype=np.float64)
                arr = np.interp(np.linspace(0.0, 1.0, n_blocks, dtype=np.float64), src_x, arr)
            slot_frames[:, kdef.slot] = np.clip(arr, float(kdef.min_val), float(kdef.max_val))

    return slot_frames, missing_optional


# ---------------------------------------------------------------------------
# Polyphonic Voice-Bank Scheduler (Matches Gestate `online-worklet.js` ABI)
# ---------------------------------------------------------------------------


def schedule_voice_bank_events(
    cartridge: WasmCartridge,
    notes: Sequence[ScoreNote],
    *,
    knobs: Mapping[str, float] | None = None,
    knob_curves: Mapping[str, np.ndarray] | None = None,
    block_frames: int = 64,
) -> tuple[list[float], list[list[Any]]]:
    """Schedule polyphonic note events onto Gestate's `voice_bank` slots (`[[sample_t, slot, value], ...]`).

    Mirrors Gestate's `online-worklet.js` / `audioalloc.Allocator` exact semantics:
      - `gateAt` = `t + 1` (1-based sample index when note starts; `0` = never triggered)
      - `offAt` = `0` while held, then `t + 1` when note ends
      - `f0` = MIDI pitch (0..127), `f1` = MIDI velocity (0..127)
      - Longest-released-first voice allocation (`Allocator._pick`).
    """
    init_slots = [0.0] * cartridge.slot_count
    knob_vals = cartridge.default_knob_values()
    if knobs:
        for kdef in cartridge.knobs:
            if kdef.id in knobs:
                knob_vals[kdef.id] = kdef.clamp_value(knobs[kdef.id])
    for kdef in cartridge.knobs:
        init_slots[kdef.slot] = float(knob_vals[kdef.id])

    if not cartridge.polyphony_banks:
        return init_slots, []

    # Use primary voice bank (first declared bank)
    rows = next(iter(cartridge.polyphony_banks.values()))
    sr = cartridge.sample_rate

    def _quant(sec: float) -> int:
        s = max(0, int(round(sec * sr)))
        return (s // block_frames) * block_frames

    # Build sorted (sample_t, is_on, order_idx, note) events; note-offs before note-ons at same sample
    raw_evs: list[tuple[int, int, int, ScoreNote]] = []
    for idx, nt in enumerate(notes):
        t_on = _quant(nt.start_sec)
        t_off = max(t_on + block_frames, _quant(nt.end_sec))
        raw_evs.append((t_on, 1, idx, nt))
        raw_evs.append((t_off, 0, idx, nt))
    raw_evs.sort(key=lambda e: (e[0], e[1], e[2]))

    # Track per-voice state: key_id -> voice_idx
    n_voices = len(rows)
    held_idx: list[int | None] = [None] * n_voices
    started_at: list[int] = [-1] * n_voices
    released_at: list[int | None] = [None] * n_voices
    changes: list[list[Any]] = []

    for t, is_on, note_idx, nt in raw_evs:
        if is_on == 1:
            # Longest-released-first free voice; if all busy, steal oldest-started held voice (`BUG-133`)
            pick = -1
            best_rel: int | None = None
            for i in range(n_voices):
                if held_idx[i] is not None:
                    continue
                r = -1 if released_at[i] is None else released_at[i]
                if best_rel is None or r < best_rel:
                    best_rel = r
                    pick = i
            if pick < 0:
                pick = min(range(n_voices), key=lambda i: started_at[i])
            held_idx[pick] = note_idx
            started_at[pick] = t
            released_at[pick] = None
            slots = rows[pick]
            midi_vel = max(1, min(127, int(round(float(nt.velocity) * 127.0))))
            changes.append([t, slots[0], t + 1])  # gateAt (1-based)
            changes.append([t, slots[1], 0])      # offAt = 0 (held)
            carry = [int(nt.pitch), midi_vel]
            for f in range(len(slots) - 2):
                changes.append([t, slots[2 + f], carry[f] if f < len(carry) else 0])
        else:
            for i in range(n_voices):
                if held_idx[i] == note_idx:
                    held_idx[i] = None
                    released_at[i] = t
                    changes.append([t, rows[i][1], t + 1])  # offAt (1-based)
                    break

    # Merge continuous per-block knob automation curves (`SPEC-055` / `WRK-062`) chronologically!
    if knob_curves:
        for kdef in cartridge.knobs:
            raw_c = knob_curves.get(kdef.id)
            if raw_c is None or len(raw_c) == 0:
                continue
            arr = np.asarray(raw_c, dtype=np.float64)
            v0 = kdef.clamp_value(float(arr[0]))
            init_slots[kdef.slot] = float(v0)
            last_v = float(v0)
            for b_idx in range(1, len(arr)):
                v = kdef.clamp_value(float(arr[b_idx]))
                if abs(v - last_v) > 1e-5:
                    changes.append([b_idx * block_frames, int(kdef.slot), float(v)])
                    last_v = float(v)
        changes.sort(key=lambda c: int(c[0]))

    return init_slots, changes


MAX_POLYPHONY_POOL_INSTANCES = 12
MAX_POLYPHONY_VOICES = 96


def count_voice_bank_hot_retriggers(
    cartridge: WasmCartridge,
    slot_changes: Sequence[Sequence[Any]],
    *,
    ring_tail_sec: float = 0.8,
) -> int:
    """Count note-ons that re-trigger a voice slot still held or mid-release (`BUG-133`)."""
    if not cartridge.polyphony_banks or not slot_changes:
        return 0
    rows = next(iter(cartridge.polyphony_banks.values()))
    gate_slots = {int(r[0]): vi for vi, r in enumerate(rows) if len(r) >= 2}
    off_slots = {int(r[1]): vi for vi, r in enumerate(rows) if len(r) >= 2}
    tail_frames = max(1, int(round(max(0.05, float(ring_tail_sec)) * float(cartridge.sample_rate))))
    last_on: dict[int, int] = {}
    last_off: dict[int, int] = {}
    hot = 0
    for ev in slot_changes:
        if len(ev) < 3:
            continue
        t = int(ev[0])
        sl = int(ev[1])
        val = float(ev[2])
        if sl in gate_slots and val > 0.0:
            vi = gate_slots[sl]
            if vi in last_on:
                off_t = last_off.get(vi, -1)
                if off_t < last_on[vi] or (t - off_t) < tail_frames:
                    hot += 1
            last_on[vi] = t
        elif sl in off_slots and val > 0.0:
            last_off[off_slots[sl]] = t
    return hot


def normalize_polyphony_setting(raw: Any) -> str | int | None:
    """Parse a voice's `polyphony` override (`None` = native, `'auto'`, or `int` in `1..64`)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        if 1 <= raw <= MAX_POLYPHONY_VOICES:
            return int(raw)
        raise ValueError(f"`polyphony` must be in 1..{MAX_POLYPHONY_VOICES}, got {raw}")
    s = str(raw).strip().lower()
    if s in ("", "native", "default", "off", "0"):
        return None
    if s == "auto":
        return "auto"
    if s.endswith("v") and s[:-1].isdigit():
        s = s[:-1]
    try:
        iv = int(s)
    except ValueError as exc:
        raise ValueError(
            f"`polyphony` must be `native`, `auto`, or an integer in 1..{MAX_POLYPHONY_VOICES}, got {raw!r}"
        ) from exc
    if not (1 <= iv <= MAX_POLYPHONY_VOICES):
        raise ValueError(f"`polyphony` must be in 1..{MAX_POLYPHONY_VOICES}, got {iv}")
    return iv


def partition_notes_for_polyphony_pool(
    notes: Sequence[ScoreNote],
    *,
    native_voices: int,
    polyphony: str | int | None,
    ring_tail_sec: float = 0.8,
) -> list[list[ScoreNote]]:
    """Partition `notes` across `1..MAX_POLYPHONY_POOL_INSTANCES` parallel WASM instances (`SPEC-103`).

    Tail-aware greedy virtual voice allocator:
      1. Prefers the lowest-index instance having a completely silent slot (`ring_until <= t_on`),
         so sparse phrases stay on 1 instance with zero extra CPU cost.
      2. Otherwise picks the longest-released slot (`held_until <= t_on` with smallest `held_until`).
      3. Otherwise steals the earliest-ending active slot across the pool.
    """
    n_list = list(notes)
    n_nat = max(1, int(native_voices))
    norm = normalize_polyphony_setting(polyphony)
    if norm is None or not n_list:
        return [n_list] if n_list else [[]]

    if norm == "auto":
        max_inst = MAX_POLYPHONY_POOL_INSTANCES
    else:
        if int(norm) <= n_nat:
            return [n_list]
        max_inst = max(1, min(MAX_POLYPHONY_POOL_INSTANCES, int(math.ceil(int(norm) / float(n_nat)))))

    if max_inst <= 1 or len(n_list) <= n_nat:
        return [n_list]

    tail_s = max(0.05, float(ring_tail_sec))
    total_slots = max_inst * n_nat
    held_until = [-1.0] * total_slots
    ring_until = [-1.0] * total_slots
    batches: list[list[ScoreNote]] = [[] for _ in range(max_inst)]

    ordered = sorted(enumerate(n_list), key=lambda pair: (float(pair[1].start_sec), int(pair[1].pitch), pair[0]))
    for _orig_idx, nt in ordered:
        t_on = float(nt.start_sec)
        t_off = max(t_on + 0.01, float(nt.end_sec))

        # Priority 1: completely silent slot (`ring_until <= t_on`), lowest instance first!
        pick = -1
        for slot in range(total_slots):
            if ring_until[slot] <= t_on + 1e-6:
                if pick < 0:
                    pick = slot
                    if slot // n_nat == 0:
                        break
                else:
                    # Prefer lowest instance; within same instance prefer oldest silent slot
                    if (slot // n_nat) < (pick // n_nat) or (
                        (slot // n_nat) == (pick // n_nat) and ring_until[slot] < ring_until[pick]
                    ):
                        pick = slot

        # Priority 2: released slot whose tail is fading (longest-released-first)
        if pick < 0:
            best_rel = float("inf")
            for slot in range(total_slots):
                if held_until[slot] <= t_on + 1e-6 and held_until[slot] < best_rel:
                    best_rel = held_until[slot]
                    pick = slot

        # Priority 3: all slots actively held -> earliest-ending active slot
        if pick < 0:
            pick = min(range(total_slots), key=lambda s: held_until[s])

        held_until[pick] = t_off
        ring_until[pick] = t_off + tail_s
        batches[pick // n_nat].append(nt)

    non_empty = [b for b in batches if b]
    return non_empty or [n_list]
