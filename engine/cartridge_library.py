"""Scalable Cartridge Metadata Index, Fuzzy Search, Favorites & Audio-Fingerprint Discovery (`SPEC-053` / `WRK-061`).

Provides:
  - Sub-50 ms lazy metadata indexing for 500+ synth/FX cartridges (reads ONLY `cartridge.json`,
    never touching `.wasm` binaries during discovery; full security validation runs lazily on load).
  - Canonical taxonomy (`family`, `tags`, `origin`) with automatic inference for legacy manifests.
  - Multi-token fuzzy search + family / origin / favorites / recents / similarity filtering.
  - Atomic persisted user library (`~/.config/super-studio/library.json`) storing favorites, recents,
    custom shelves, and `wasm_sha256`-keyed deterministic audio fingerprints.
  - Deterministic 0.35 s audio-fingerprint analyzer (`brightness`, `attack`, `noisiness`, `warmth`)
    powering "Find Similar" and the interactive 2D Timbre Map (with instant metadata fallback).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Mapping, Sequence

import numpy as np

from .wasm_cartridge import (
    CARTRIDGE_FORMAT_VERSION,
    _iter_cartridge_dirs,
    default_wasm_search_roots,
    is_safe_cartridge_id,
    parse_cartridge_tags,
)
from .wasm_fx import (
    FX_CARTRIDGE_FORMAT_VERSION,
    default_wasm_fx_search_dirs,
)

SYNTH_FAMILIES: tuple[str, ...] = (
    "keys",
    "strings",
    "winds",
    "brass",
    "percussion",
    "bells",
    "pads",
    "experimental",
)

FX_FAMILIES: tuple[str, ...] = (
    "reverb",
    "delay",
    "saturation",
    "modulation",
    "filter",
    "experimental",
)

FAMILY_LABELS: dict[str, str] = {
    "keys": "Keys",
    "strings": "Strings",
    "winds": "Winds",
    "brass": "Brass",
    "percussion": "Perc",
    "bells": "Bells",
    "pads": "Pads",
    "experimental": "Exp",
    "reverb": "Reverb",
    "delay": "Delay",
    "saturation": "Sat",
    "modulation": "Mod",
    "filter": "Filter",
    "color": "Sat",
    "fx": "FX",
}

FAMILY_COLORS: dict[str, int] = {
    "keys": 0x38BDF8,
    "strings": 0xF59E0B,
    "winds": 0x34D399,
    "brass": 0xFB923C,
    "percussion": 0xFB7185,
    "bells": 0x60A5FA,
    "pads": 0xA78BFA,
    "experimental": 0xE879F9,
    "reverb": 0x38BDF8,
    "delay": 0x2DD4BF,
    "saturation": 0xFB7185,
    "modulation": 0xA78BFA,
    "filter": 0xFBBF24,
}


def default_library_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "super-studio" / "library.json"


@dataclass(frozen=True)
class AudioFingerprint:
    """Normalized `[0, 1]` timbre descriptor for similarity ranking and 2D Timbre Map plotting."""

    brightness: float  # 0=sub/dark -> 1=icy/bright (log spectral centroid)
    attack: float      # 0=slow pad/bow swell -> 1=crisp percussive transient
    noisiness: float   # 0=pure harmonic -> 1=metallic/noisy/chaotic
    warmth: float      # 0=thin/high -> 1=deep sub/warm low-end weight
    measured: bool = False  # True when computed from real audio; False for metadata fallback

    def to_dict(self) -> dict[str, Any]:
        return {
            "brightness": round(float(self.brightness), 4),
            "attack": round(float(self.attack), 4),
            "noisiness": round(float(self.noisiness), 4),
            "warmth": round(float(self.warmth), 4),
            "measured": bool(self.measured),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> AudioFingerprint | None:
        if not isinstance(raw, Mapping):
            return None
        try:
            return cls(
                brightness=max(0.0, min(1.0, float(raw.get("brightness", 0.5)))),
                attack=max(0.0, min(1.0, float(raw.get("attack", 0.5)))),
                noisiness=max(0.0, min(1.0, float(raw.get("noisiness", 0.3)))),
                warmth=max(0.0, min(1.0, float(raw.get("warmth", 0.5)))),
                measured=bool(raw.get("measured", True)),
            )
        except (TypeError, ValueError):
            return None


@dataclass(frozen=True)
class CartridgeIndexEntry:
    """Lightweight metadata-only index row (loaded without reading `.wasm` binaries)."""

    kind: str  # "synth" | "fx"
    id: str
    name: str
    family: str
    tags: tuple[str, ...]
    author: str
    origin: str  # "project" | "builtin" | "user"
    description: str
    wasm_sha256: str
    wasm_size_bytes: int
    polyphony_mode: str
    knob_count: int
    preset_count: int
    preset_labels: tuple[str, ...]
    cartridge_dir: Path
    manifest_path: Path
    default_tail_sec: float = 1.0
    playing_tips: str = ""
    fingerprint: AudioFingerprint | None = None

    def effective_fingerprint(self, cached_fp: AudioFingerprint | None = None) -> AudioFingerprint:
        if cached_fp is not None:
            return cached_fp
        if self.fingerprint is not None:
            return self.fingerprint
        return fallback_fingerprint_from_entry(self)

    def to_dict(self, *, is_favorite: bool = False, cached_fp: AudioFingerprint | None = None) -> dict[str, Any]:
        fp = self.effective_fingerprint(cached_fp)
        return {
            "kind": self.kind,
            "id": self.id,
            "name": self.name,
            "family": self.family,
            "tags": list(self.tags),
            "author": self.author,
            "origin": self.origin,
            "description": self.description,
            "playing_tips": self.playing_tips,
            "wasm_sha256": self.wasm_sha256,
            "wasm_size_bytes": self.wasm_size_bytes,
            "polyphony_mode": self.polyphony_mode,
            "knob_count": self.knob_count,
            "preset_count": self.preset_count,
            "preset_labels": list(self.preset_labels),
            "favorite": bool(is_favorite),
            "fingerprint": fp.to_dict(),
        }


def infer_family(kind: str, cid: str, name: str, category: str = "", tags: Sequence[str] = ()) -> str:
    """Infer canonical family cleanly when a legacy manifest omits `family`."""
    raw = str(category or "").strip().lower()
    if kind == "fx":
        if raw in ("reverb", "delay", "saturation", "modulation", "filter", "experimental"):
            return raw
        if raw == "color":
            return "saturation"
        blob = f"{cid} {name} {' '.join(tags)}".lower()
        if any(k in blob for k in ("reverb", "hall", "spring", "shimmer")):
            return "reverb"
        if any(k in blob for k in ("tape", "delay", "loop", "echo", "memory")):
            return "delay"
        if any(k in blob for k in ("chorus", "rotary", "leslie", "phaser", "flanger")):
            return "modulation"
        if any(k in blob for k in ("crush", "bit", "sat", "chalk", "drive", "posterize")):
            return "saturation"
        if any(k in blob for k in ("robot", "water", "drop", "ring", "vocod")):
            return "experimental"
        return "experimental"

    if raw in SYNTH_FAMILIES:
        return raw
    blob = f"{cid} {name} {' '.join(tags)}".lower()
    if any(k in blob for k in ("bell", "monolith", "gamelan", "chime", "triangle", "marimba", "gong", "anvil")):
        return "bells"
    if any(k in blob for k in ("drum", "membrane", "cymbal", "timpani", "perc", "kit", "guiro", "guira", "shaker")):
        return "percussion"
    if any(k in blob for k in ("violin", "erhu", "cello", "bottleneck", "guitar", "string", "bow")):
        return "strings"
    if any(k in blob for k in ("tuba", "horn", "brass", "trumpet")):
        return "brass"
    if any(k in blob for k in ("wind", "flute", "pipe", "clarinet", "sax", "ocarina", "okariina", "harmonica")):
        return "winds"
    if any(k in blob for k in ("epiano", "rhodes", "piano", "polysaw", "organ", "keys")):
        return "keys"
    if any(k in blob for k in ("pad", "hull_tear", "drone", "ambient", "choir")):
        return "pads"
    return "experimental"


def _classify_origin(root: Path, kind: str) -> str:
    repo_root = Path(__file__).resolve().parent.parent
    builtin = (repo_root / "models" / ("wasm" if kind == "synth" else "wasm_fx")).resolve()
    r = root.expanduser().resolve()
    if r == builtin:
        return "builtin"
    if r.name in ("wasm", "wasm_fx") and (r.parent / "studio.json").is_file():
        return "project"
    return "user"


# Fast per-manifest cache keyed by `(manifest_path_str, mtime_ns, size)`
_MANIFEST_CACHE: dict[tuple[str, int, int, str, str], CartridgeIndexEntry] = {}


def _parse_index_entry(manifest_path: Path, kind: str, origin: str) -> CartridgeIndexEntry | None:
    try:
        st = manifest_path.stat()
    except OSError:
        return None
    ckey = (str(manifest_path), int(st.st_mtime_ns), int(st.st_size), kind, origin)
    hit = _MANIFEST_CACHE.get(ckey)
    if hit is not None:
        return hit

    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(doc, dict):
        return None

    expected_fmt = CARTRIDGE_FORMAT_VERSION if kind == "synth" else FX_CARTRIDGE_FORMAT_VERSION
    if str(doc.get("format") or "").strip() != expected_fmt:
        return None

    cart_dir = manifest_path.parent
    cid = str(doc.get("id") or cart_dir.name).strip()
    if not is_safe_cartridge_id(cid):
        return None

    wasm_sec = doc.get("wasm")
    if not isinstance(wasm_sec, dict):
        return None
    wasm_rel = str(wasm_sec.get("file") or ("synth.wasm" if kind == "synth" else "fx.wasm")).strip()
    if not wasm_rel or "/" in wasm_rel or "\\" in wasm_rel or ".." in wasm_rel:
        return None
    wasm_path = cart_dir / wasm_rel
    try:
        wasm_size = int(wasm_path.stat().st_size)
    except OSError:
        return None

    name = str(doc.get("name") or cid).strip() or cid
    author = str(doc.get("author") or "unknown").strip() or "unknown"
    tags = parse_cartridge_tags(doc.get("tags"))
    raw_fam = str(doc.get("family") or doc.get("category") or "").strip().lower()
    family = infer_family(kind, cid, name, raw_fam, tags)
    description = str(doc.get("description") or "").strip()
    playing_tips = str(doc.get("playing_tips") or "").strip()
    presets_raw = doc.get("presets") if isinstance(doc.get("presets"), list) else []
    preset_labels = tuple(
        str(pr.get("label") or pr.get("id") or "").strip()
        for pr in presets_raw
        if isinstance(pr, dict) and str(pr.get("label") or pr.get("id") or "").strip()
    )
    knobs_raw = doc.get("knobs") if isinstance(doc.get("knobs"), list) else []
    poly_sec = doc.get("polyphony") if isinstance(doc.get("polyphony"), dict) else {}
    poly_mode = str(poly_sec.get("mode") or ("audio_fx" if kind == "fx" else "monophonic")).strip()
    fp = AudioFingerprint.from_dict(doc.get("fingerprint"))

    entry = CartridgeIndexEntry(
        kind=kind,
        id=cid,
        name=name,
        family=family,
        tags=tags,
        author=author,
        origin=origin,
        description=description,
        wasm_sha256=str(wasm_sec.get("sha256") or "").strip().lower(),
        wasm_size_bytes=wasm_size,
        polyphony_mode=poly_mode,
        knob_count=len(knobs_raw),
        preset_count=len(preset_labels),
        preset_labels=preset_labels,
        cartridge_dir=cart_dir,
        manifest_path=manifest_path,
        default_tail_sec=max(0.0, float(doc.get("default_tail_sec", 1.0))),
        playing_tips=playing_tips,
        fingerprint=fp,
    )
    _MANIFEST_CACHE[ckey] = entry
    return entry


def scan_cartridge_index(
    kind: str = "synth",
    search_roots: Sequence[Path | str] | None = None,
) -> list[CartridgeIndexEntry]:
    """Fast lazy metadata scan (`~10–40 ms` for 500+ cartridges) reading ONLY `cartridge.json`."""
    k = "fx" if str(kind).strip().lower() == "fx" else "synth"
    if search_roots is not None:
        roots = [Path(r).expanduser() for r in search_roots]
    else:
        roots = default_wasm_fx_search_dirs() if k == "fx" else default_wasm_search_roots()

    entries: list[CartridgeIndexEntry] = []
    seen_keys: set[tuple[str, str]] = set()
    for root in roots:
        if not root.is_dir():
            continue
        origin = _classify_origin(root, k)
        for sub in _iter_cartridge_dirs(root):
            ent = _parse_index_entry(sub / "cartridge.json", k, origin)
            if ent is None:
                continue
            dedup_key = (ent.id, ent.wasm_sha256 or str(ent.cartridge_dir))
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            entries.append(ent)
    entries.sort(key=lambda e: (e.name.lower(), e.id.lower()))
    return entries


# ---------------------------------------------------------------------------
# Deterministic Audio-Fingerprint Analyzer, Fallback & Similarity
# ---------------------------------------------------------------------------


def compute_audio_fingerprint(audio: np.ndarray, sample_rate: int = 48000) -> AudioFingerprint:
    """Compute bounded `[0, 1]` `(brightness, attack, noisiness, warmth)` timbre features (pure NumPy)."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 2:
        mono = np.mean(arr, axis=1)
    else:
        mono = arr.reshape(-1)
    if len(mono) < 64 or float(np.max(np.abs(mono))) < 1e-6:
        return AudioFingerprint(brightness=0.5, attack=0.5, noisiness=0.2, warmth=0.5, measured=True)

    sr = max(8000, int(sample_rate))
    # Trim leading silence so attack measurement reflects true onset
    abs_m = np.abs(mono)
    peak = float(np.max(abs_m))
    nz = np.where(abs_m >= peak * 0.02)[0]
    start = int(nz[0]) if len(nz) else 0
    seg = mono[start : min(len(mono), start + int(0.45 * sr))]
    if len(seg) < 64:
        seg = mono[: min(len(mono), int(0.45 * sr))]

    # 1. Brightness & Warmth via Hann-windowed magnitude spectrum
    n_fft = 1 << min(14, max(8, int(math.ceil(math.log2(max(256, len(seg)))))))
    win = np.hanning(len(seg))
    spec = np.abs(np.fft.rfft(seg * win, n=n_fft)) + 1e-12
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))
    power = spec * spec
    tot_pow = float(np.sum(power)) + 1e-18

    centroid = float(np.sum(freqs * power) / tot_pow)
    # Map log2(80 Hz .. 7500 Hz) -> [0, 1]
    brightness = (math.log2(max(80.0, min(7500.0, centroid))) - math.log2(80.0)) / (
        math.log2(7500.0) - math.log2(80.0)
    )

    low_pow = float(np.sum(power[freqs <= 420.0]))
    warmth = max(0.0, min(1.0, (low_pow / tot_pow) ** 0.55))

    # 2. Attack sharpness: fast rise time to peak + early-vs-late energy ratio
    seg_abs = np.abs(seg)
    pk_idx = int(np.argmax(seg_abs))
    rise_ms = (pk_idx / float(sr)) * 1000.0
    rise_score = 1.0 - min(1.0, rise_ms / 180.0)
    early_n = max(32, int(0.045 * sr))
    early_rms = float(np.sqrt(np.mean(seg[:early_n] ** 2))) + 1e-12
    late_seg = seg[early_n:] if len(seg) > early_n * 2 else seg
    late_rms = float(np.sqrt(np.mean(late_seg ** 2))) + 1e-12
    crest_ratio = min(1.0, early_rms / (early_rms + late_rms))
    attack = max(0.0, min(1.0, 0.58 * rise_score + 0.42 * crest_ratio))

    # 3. Noisiness: Wiener spectral flatness (geometric / arithmetic mean) + ZCR blend
    active_spec = spec[(freqs >= 120.0) & (freqs <= 10000.0)]
    if len(active_spec) > 8:
        gmean = float(np.exp(np.mean(np.log(active_spec + 1e-12))))
        amean = float(np.mean(active_spec)) + 1e-12
        flatness = min(1.0, (gmean / amean) ** 0.45)
    else:
        flatness = 0.25
    zcr = float(np.mean(np.abs(np.diff(np.signbit(seg).astype(np.int8)))))
    noisiness = max(0.0, min(1.0, 0.72 * flatness + 0.28 * min(1.0, zcr * 5.0)))

    return AudioFingerprint(
        brightness=round(float(max(0.0, min(1.0, brightness))), 4),
        attack=round(float(max(0.0, min(1.0, attack))), 4),
        noisiness=round(float(max(0.0, min(1.0, noisiness))), 4),
        warmth=round(float(max(0.0, min(1.0, warmth))), 4),
        measured=True,
    )


def fallback_fingerprint_from_entry(entry: CartridgeIndexEntry) -> AudioFingerprint:
    """Deterministic metadata-derived 2D Timbre Map position so 500+ un-indexed cartridges plot meaningfully right away."""
    fam_anchors: dict[str, tuple[float, float, float, float]] = {
        "keys": (0.50, 0.74, 0.18, 0.58),
        "strings": (0.58, 0.28, 0.30, 0.52),
        "winds": (0.54, 0.34, 0.34, 0.46),
        "brass": (0.32, 0.42, 0.22, 0.84),
        "percussion": (0.48, 0.92, 0.68, 0.62),
        "bells": (0.64, 0.84, 0.38, 0.46),
        "pads": (0.40, 0.14, 0.28, 0.72),
        "experimental": (0.68, 0.58, 0.58, 0.40),
        "reverb": (0.54, 0.20, 0.36, 0.52),
        "delay": (0.44, 0.30, 0.32, 0.64),
        "saturation": (0.72, 0.72, 0.76, 0.42),
        "modulation": (0.56, 0.42, 0.26, 0.58),
        "filter": (0.60, 0.50, 0.42, 0.48),
    }
    b, a, n, w = fam_anchors.get(entry.family, (0.50, 0.50, 0.35, 0.50))
    blob = f"{entry.id} {entry.name} {' '.join(entry.tags)} {entry.description}".lower()
    if any(k in blob for k in ("deep", "sub", "dark", "tuba", "bass", "abyss", "doom", "hull")):
        b -= 0.18
        w += 0.22
    if any(k in blob for k in ("bright", "ice", "glacial", "shimmer", "crystal", "triangle", "cymbal", "8bit", "crush", "chalk")):
        b += 0.20
    if any(k in blob for k in ("bell", "anvil", "clang", "drum", "marimba", "drop", "water", "sproing", "perc", "hit")):
        a += 0.16
    if any(k in blob for k in ("pad", "bow", "tear", "groan", "swell", "theremin", "erhu", "violin", "reverb", "memory", "loop")):
        a -= 0.18
    if any(k in blob for k in ("metal", "cymbal", "tear", "crush", "chalk", "robot", "grit", "noise", "industrial", "stepper")):
        n += 0.22

    # Tiny deterministic jitter from ID hash so siblings never stack on the exact same pixel
    h = hashlib.sha256(entry.id.encode("utf-8")).digest()
    jb = ((h[0] / 255.0) - 0.5) * 0.16
    ja = ((h[1] / 255.0) - 0.5) * 0.18
    jn = ((h[2] / 255.0) - 0.5) * 0.10
    return AudioFingerprint(
        brightness=round(max(0.08, min(0.88, b + jb)), 4),
        attack=round(max(0.08, min(0.88, a + ja)), 4),
        noisiness=round(max(0.06, min(0.94, n + jn)), 4),
        warmth=round(max(0.05, min(0.95, w)), 4),
        measured=False,
    )


def fingerprint_distance(a: AudioFingerprint, b: AudioFingerprint) -> float:
    return math.sqrt(
        1.30 * ((a.brightness - b.brightness) ** 2)
        + 1.25 * ((a.attack - b.attack) ** 2)
        + 1.00 * ((a.noisiness - b.noisiness) ** 2)
        + 0.85 * ((a.warmth - b.warmth) ** 2)
    )


def index_cartridge_fingerprint(
    entry: CartridgeIndexEntry,
    *,
    library_store: CartridgeLibraryStore | None = None,
    wasm_engine: Any | None = None,
) -> AudioFingerprint:
    """Render a deterministic ~0.35 s probe through the cartridge and cache its audio fingerprint."""
    if entry.kind == "fx":
        from .wasm_fx import process_wasm_fx

        sr = 48000
        n = int(0.40 * sr)
        t = np.arange(n, dtype=np.float64) / float(sr)
        # Standardized broadband + harmonic probe (impulse + decaying chord tone)
        rng = np.random.default_rng(1337)
        probe = (
            0.35 * np.sin(2.0 * math.pi * 220.0 * t) * np.exp(-5.0 * t)
            + 0.22 * np.sin(2.0 * math.pi * 330.0 * t) * np.exp(-6.0 * t)
            + 0.18 * rng.standard_normal(n) * np.exp(-42.0 * t)
        ).astype(np.float32)
        stereo = np.stack([probe, probe], axis=-1)
        out, _, _ = process_wasm_fx(stereo, sr, str(entry.cartridge_dir), extend_tail=False)
        fp = compute_audio_fingerprint(out, sr)
    else:
        from .protocol import RenderRequest
        from .wasm_synth_engine import WasmSynthEngine

        pitch = 36 if entry.family in ("brass", "percussion") else (48 if "deep" in entry.tags else 60)
        req = RenderRequest(
            phrase_notes=({"start_beat": 0.0, "dur_beats": 0.75, "pitch": pitch, "velocity": 108},),
            length_bars=0.5,
            bpm=120.0,
            key="C major",
            voice_name=entry.name,
            voice_role="instrument",
            caption="fingerprint probe",
            model_ref=str(entry.cartridge_dir),
            params={"tail_sec": 0.25, "skip_eval": True, "use_physics_fallback": True},
        )
        owned = wasm_engine is None
        eng = wasm_engine if wasm_engine is not None else WasmSynthEngine()
        try:
            res = eng.render(req)
        finally:
            if owned:
                eng.close()
        fp = compute_audio_fingerprint(res.audio, res.sample_rate)

    if library_store is not None and entry.wasm_sha256:
        library_store.set_fingerprint(entry.wasm_sha256, fp)
    return fp


def find_similar_entries(
    target: CartridgeIndexEntry,
    entries: Sequence[CartridgeIndexEntry],
    *,
    library_store: CartridgeLibraryStore | None = None,
    top_k: int = 8,
) -> list[tuple[CartridgeIndexEntry, float]]:
    """Return `(entry, similarity_score_0_to_1)` sorted most similar first (excluding `target`)."""
    t_fp = target.effective_fingerprint(library_store.get_fingerprint(target.wasm_sha256) if library_store else None)
    scored: list[tuple[float, CartridgeIndexEntry]] = []
    t_tags = set(target.tags)
    for ent in entries:
        if ent.id == target.id and ent.wasm_sha256 == target.wasm_sha256:
            continue
        e_fp = ent.effective_fingerprint(library_store.get_fingerprint(ent.wasm_sha256) if library_store else None)
        dist = fingerprint_distance(t_fp, e_fp)
        fam_bonus = -0.08 if ent.family == target.family else 0.0
        tag_overlap = len(t_tags & set(ent.tags))
        tag_bonus = -0.03 * min(4, tag_overlap)
        eff_dist = max(0.0, dist + fam_bonus + tag_bonus)
        scored.append((eff_dist, ent))
    scored.sort(key=lambda pair: (pair[0], pair[1].name.lower()))
    out: list[tuple[CartridgeIndexEntry, float]] = []
    for d, ent in scored[: max(1, int(top_k))]:
        sim = max(0.0, min(1.0, 1.0 - (d / 1.6)))
        out.append((ent, round(sim, 3)))
    return out


# ---------------------------------------------------------------------------
# Fuzzy Search & Filtering
# ---------------------------------------------------------------------------


def _fuzzy_subseq_score(token: str, text: str) -> float:
    """Return `> 0` if `token` appears in `text` (prefix > word-start > substring > subsequence)."""
    if not token:
        return 1.0
    if not text:
        return 0.0
    if text == token:
        return 120.0
    if text.startswith(token):
        return 95.0
    idx = text.find(token)
    if idx >= 0:
        word_start = idx == 0 or text[idx - 1] in (" ", "_", "-", "/", "(")
        return 75.0 if word_start else 55.0
    # Ordered fuzzy subsequence match (e.g. "mbl" -> "monolith bell")
    ti = 0
    consec = 0
    best_consec = 0
    for ch in text:
        if ch == token[ti]:
            ti += 1
            consec += 1
            best_consec = max(best_consec, consec)
            if ti == len(token):
                return 22.0 + 4.0 * best_consec - 0.1 * len(text)
        else:
            consec = 0
    return 0.0


def score_cartridge_query(entry: CartridgeIndexEntry, query: str) -> float:
    q = str(query or "").strip().lower()
    if not q:
        return 1.0
    tokens = [t for t in q.replace(",", " ").split() if t]
    if not tokens:
        return 1.0
    name_l = entry.name.lower()
    id_l = entry.id.lower()
    fam_l = entry.family.lower()
    author_l = entry.author.lower()
    desc_l = entry.description.lower()
    presets_l = " ".join(entry.preset_labels).lower()

    total = 0.0
    for tok in tokens:
        best = max(
            1.35 * _fuzzy_subseq_score(tok, name_l),
            1.25 * _fuzzy_subseq_score(tok, id_l),
            1.20 * max((_fuzzy_subseq_score(tok, tg) for tg in entry.tags), default=0.0),
            1.10 * _fuzzy_subseq_score(tok, fam_l),
            0.95 * _fuzzy_subseq_score(tok, presets_l),
            0.85 * _fuzzy_subseq_score(tok, desc_l),
            0.75 * _fuzzy_subseq_score(tok, author_l),
        )
        if best <= 0.0:
            return 0.0
        total += best
    return total


def search_cartridge_entries(
    entries: Sequence[CartridgeIndexEntry],
    *,
    query: str = "",
    family: str = "",
    origin: str = "",
    favorites_only: bool = False,
    recent_only: bool = False,
    similar_to: str = "",
    library_store: CartridgeLibraryStore | None = None,
) -> list[CartridgeIndexEntry]:
    """Filter and rank cartridge entries with instant fuzzy search, pills, and optional similarity sort."""
    fam_f = str(family or "").strip().lower()
    org_f = str(origin or "").strip().lower()
    sim_id = str(similar_to or "").strip()

    favs = library_store.favorites_set(entries[0].kind) if (library_store and entries) else set()
    rec_order = library_store.recents_list(entries[0].kind) if (library_store and entries) else []
    rec_rank = {cid: idx for idx, cid in enumerate(rec_order)}

    pool: list[CartridgeIndexEntry] = []
    for e in entries:
        if fam_f and fam_f != "all" and e.family != fam_f:
            continue
        if org_f and org_f != "all" and e.origin != org_f:
            continue
        if favorites_only and e.id not in favs:
            continue
        if recent_only and e.id not in rec_rank:
            continue
        pool.append(e)

    if sim_id:
        target = next((e for e in entries if e.id == sim_id), None)
        if target is not None:
            ranked = find_similar_entries(target, pool, library_store=library_store, top_k=max(16, len(pool)))
            pool = [e for e, _ in ranked]
            if query.strip():
                pool = [e for e in pool if score_cartridge_query(e, query) > 0.0]
            return pool

    q = str(query or "").strip()
    if q:
        scored: list[tuple[float, int, str, CartridgeIndexEntry]] = []
        for e in pool:
            sc = score_cartridge_query(e, q)
            if sc > 0.0:
                fav_boost = 1 if e.id in favs else 0
                scored.append((-sc, -fav_boost, e.name.lower(), e))
        scored.sort(key=lambda t: (t[0], t[1], t[2]))
        return [t[3] for t in scored]

    if recent_only:
        pool.sort(key=lambda e: (rec_rank.get(e.id, 9999), e.name.lower()))
        return pool

    # Default sort: favorites gently floated first, then alphabetical by display name
    pool.sort(key=lambda e: (0 if e.id in favs else 1, e.name.lower(), e.id.lower()))
    return pool


# ---------------------------------------------------------------------------
# Atomic User Library Store (`~/.config/super-studio/library.json`)
# ---------------------------------------------------------------------------


class CartridgeLibraryStore:
    """Fail-safe, atomically persisted user favorites, recents, shelves, and audio fingerprints."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path: Path = Path(path).expanduser() if path is not None else default_library_path()
        self._data: dict[str, Any] = self._empty_doc()
        self.reload()

    @staticmethod
    def _empty_doc() -> dict[str, Any]:
        return {
            "version": 1,
            "favorites": {"synth": [], "fx": []},
            "recents": {"synth": [], "fx": []},
            "shelves": {},
            "fingerprints": {},
        }

    def reload(self) -> None:
        doc = self._empty_doc()
        try:
            if self.path.is_file():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for sec in ("favorites", "recents"):
                        s = raw.get(sec)
                        if isinstance(s, dict):
                            for k in ("synth", "fx"):
                                vals = s.get(k)
                                if isinstance(vals, list):
                                    doc[sec][k] = [str(v) for v in vals if str(v).strip()]
                    sh = raw.get("shelves")
                    if isinstance(sh, dict):
                        doc["shelves"] = {
                            str(k): [str(x) for x in v if str(x).strip()]
                            for k, v in sh.items()
                            if isinstance(v, list)
                        }
                    fps = raw.get("fingerprints")
                    if isinstance(fps, dict):
                        doc["fingerprints"] = {str(k).lower(): v for k, v in fps.items() if isinstance(v, dict)}
        except Exception:
            # NEG-02: corrupt library.json degrades safely to empty defaults
            doc = self._empty_doc()
        self._data = doc

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    @staticmethod
    def _norm_kind(kind: str) -> str:
        return "fx" if str(kind).strip().lower() == "fx" else "synth"

    def favorites_set(self, kind: str = "synth") -> set[str]:
        return set(self._data["favorites"].get(self._norm_kind(kind), ()))

    def is_favorite(self, cartridge_id: str, kind: str = "synth") -> bool:
        return str(cartridge_id) in self.favorites_set(kind)

    def set_favorite(self, cartridge_id: str, enabled: bool, kind: str = "synth") -> bool:
        k = self._norm_kind(kind)
        cid = str(cartridge_id or "").strip()
        if not cid:
            return False
        cur = [x for x in self._data["favorites"].get(k, []) if x != cid]
        if enabled:
            cur.insert(0, cid)
        self._data["favorites"][k] = cur
        self.save()
        return enabled

    def toggle_favorite(self, cartridge_id: str, kind: str = "synth") -> bool:
        want = not self.is_favorite(cartridge_id, kind)
        return self.set_favorite(cartridge_id, want, kind)

    def recents_list(self, kind: str = "synth") -> list[str]:
        return list(self._data["recents"].get(self._norm_kind(kind), ()))

    def record_recent(self, cartridge_id: str, kind: str = "synth", *, max_items: int = 24) -> None:
        k = self._norm_kind(kind)
        cid = str(cartridge_id or "").strip()
        if not cid:
            return
        cur = [x for x in self._data["recents"].get(k, []) if x != cid]
        cur.insert(0, cid)
        self._data["recents"][k] = cur[:max_items]
        self.save()

    def set_shelf(self, shelf_name: str, cartridge_ids: Sequence[str]) -> None:
        name = str(shelf_name or "").strip()
        if not name:
            return
        self._data["shelves"][name] = [str(x).strip() for x in cartridge_ids if str(x).strip()]
        self.save()

    def shelves(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self._data["shelves"].items()}

    def get_fingerprint(self, wasm_sha256: str) -> AudioFingerprint | None:
        key = str(wasm_sha256 or "").strip().lower()
        if not key:
            return None
        return AudioFingerprint.from_dict(self._data["fingerprints"].get(key))

    def set_fingerprint(self, wasm_sha256: str, fp: AudioFingerprint) -> None:
        key = str(wasm_sha256 or "").strip().lower()
        if not key:
            return
        self._data["fingerprints"][key] = fp.to_dict()
        self.save()
