"""Project Portability Audit & Self-Contained Project Bundle (`WRK-034` / `SPEC-042`).

Makes any Super Studio project directory (`studio.json` + `audio/`) 100% self-contained and
portable across machines, folder moves, and future voice-library or WASM cartridge updates:
  - Copies external `reference_audio_path` files into `project/assets/<sha12>_<name>` and
    rewrites voice paths to portable POSIX project-relative paths (`assets/...` or `audio/...`).
  - Copies used WASM synth cartridges into `project/wasm/<id>/`.
  - Copies used WASM FX cartridges into `project/wasm_fx/<id>/`.
  - Writes `project/bundle_manifest.json` and optionally exports a clean portable `.zip`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Mapping, Sequence
import zipfile

from core import ProvenanceGraph, SCHEMA_VERSION
from .wasm_cartridge import default_wasm_search_roots, load_cartridge, resolve_cartridge
from .wasm_fx import default_wasm_fx_search_dirs, load_fx_cartridge, resolve_fx_cartridge

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-]+")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_basename(name: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", name.strip()).strip("._")
    return cleaned or "asset.wav"


def _voice_wasm_cartridge_ids(voice_payload: Mapping[str, Any]) -> list[str]:
    if str(voice_payload.get("engine_id") or "").strip().lower() != "wasm_synth":
        return []
    found: list[str] = []
    mref = str(voice_payload.get("model_ref") or "").strip()
    if mref:
        found.append(mref)
    dp = voice_payload.get("default_params")
    if isinstance(dp, Mapping):
        cid = str(dp.get("cartridge_id") or dp.get("cartridge") or "").strip()
        if cid and cid not in found:
            found.append(cid)
    return found


def _collect_used_wasm_ids(graph: ProvenanceGraph) -> tuple[list[str], list[str]]:
    synths: list[str] = []
    fxs: list[str] = []
    for vn in graph.nodes(kind="voice"):
        for cid in _voice_wasm_cartridge_ids(vn.payload):
            if cid not in synths:
                synths.append(cid)
    for fn in graph.nodes(kind="fx_chain"):
        for mod in fn.payload.get("modules") or ():
            if isinstance(mod, Mapping) and str(mod.get("type") or "").lower() == "wasm_fx":
                cid = str(mod.get("cartridge_id") or "").strip()
                if cid and cid not in fxs:
                    fxs.append(cid)
    return sorted(synths), sorted(fxs)


def _resolve_ref_file(project_dir: Path, ref_raw: str) -> Path | None:
    p = Path(ref_raw).expanduser()
    if not p.is_absolute():
        cand = (project_dir / p).resolve()
        if cand.is_file():
            return cand
    if p.is_file():
        return p.resolve()
    for sub in ("assets", "audio"):
        fb = (project_dir / sub / p.name).resolve()
        if fb.is_file():
            return fb
    return None


def _is_relative_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


@dataclass
class ProjectAuditReport:
    project_dir: str
    schema_version: str
    migration_history: list[str] = field(default_factory=list)
    node_count: int = 0
    audio_blobs_referenced: int = 0
    missing_audio_blobs: list[str] = field(default_factory=list)
    external_reference_paths: list[dict[str, str]] = field(default_factory=list)
    missing_reference_paths: list[dict[str, str]] = field(default_factory=list)
    unbundled_wasm_synths: list[str] = field(default_factory=list)
    unbundled_wasm_fx: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_self_contained(self) -> bool:
        return (
            not self.missing_audio_blobs
            and not self.external_reference_paths
            and not self.missing_reference_paths
            and not self.unbundled_wasm_synths
            and not self.unbundled_wasm_fx
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_dir": self.project_dir,
            "schema_version": self.schema_version,
            "migration_history": list(self.migration_history),
            "node_count": self.node_count,
            "audio_blobs_referenced": self.audio_blobs_referenced,
            "missing_audio_blobs": list(self.missing_audio_blobs),
            "external_reference_paths": list(self.external_reference_paths),
            "missing_reference_paths": list(self.missing_reference_paths),
            "unbundled_wasm_synths": list(self.unbundled_wasm_synths),
            "unbundled_wasm_fx": list(self.unbundled_wasm_fx),
            "is_self_contained": self.is_self_contained,
            "warnings": list(self.warnings),
        }


def audit_project(project_dir: Path | str, graph: ProvenanceGraph) -> ProjectAuditReport:
    """Run a read-only compatibility & self-containment audit on a project directory + graph."""
    pdir = Path(project_dir).expanduser().resolve()
    rep = ProjectAuditReport(
        project_dir=str(pdir),
        schema_version=SCHEMA_VERSION,
        migration_history=list(graph.migration_history),
        node_count=len(graph.nodes()),
    )

    audio_dir = pdir / "audio"
    seen_shas: set[str] = set()
    for rn in graph.nodes(kind="realization"):
        sha = str(rn.payload.get("audio_sha256") or "").strip()
        if not sha or sha in seen_shas:
            continue
        seen_shas.add(sha)
        if not (audio_dir / f"{sha}.wav").is_file():
            rep.missing_audio_blobs.append(f"{rn.id}:{sha[:12]}")
    rep.audio_blobs_referenced = len(seen_shas)

    for vn in graph.nodes(kind="voice"):
        t_sha = str(vn.payload.get("timbre_ref_sha") or "").strip()
        if t_sha and t_sha not in seen_shas:
            seen_shas.add(t_sha)
            if not (audio_dir / f"{t_sha}.wav").is_file():
                rep.missing_audio_blobs.append(f"{vn.id}:{t_sha[:12]}")
        refs: list[tuple[str, str]] = []
        r0 = str(vn.payload.get("reference_audio_path") or "").strip()
        if r0:
            refs.append(("payload.reference_audio_path", r0))
        dp = vn.payload.get("default_params")
        if isinstance(dp, Mapping):
            r1 = str(dp.get("reference_audio_path") or "").strip()
            if r1:
                refs.append(("default_params.reference_audio_path", r1))
            t_dict = dp.get("tuning")
            if isinstance(t_dict, Mapping):
                scl_p = str(t_dict.get("scl_path") or "").strip()
                if scl_p:
                    refs.append(("default_params.tuning.scl_path", scl_p))
        for field_name, raw_ref in refs:
            resolved = _resolve_ref_file(pdir, raw_ref)
            if resolved is None:
                rep.missing_reference_paths.append({"voice_id": vn.id, "field": field_name, "path": raw_ref})
                rep.warnings.append(f"Voice `{vn.id}` references missing file `{raw_ref}`")
            elif Path(raw_ref).is_absolute() or not _is_relative_under(resolved, pdir):
                rep.external_reference_paths.append({"voice_id": vn.id, "field": field_name, "path": raw_ref})
    rep.audio_blobs_referenced = len(seen_shas)

    for tn in graph.nodes(kind="text"):
        if str(tn.payload.get("role") or "").strip().lower() != "tuning":
            continue
        raw_t = str(tn.payload.get("value") or "").strip()
        if not raw_t:
            continue
        try:
            t_obj = json.loads(raw_t)
        except Exception:
            continue
        if isinstance(t_obj, Mapping) and str(t_obj.get("scl_path") or "").strip():
            raw_sp = str(t_obj["scl_path"]).strip()
            resolved_sp = _resolve_ref_file(pdir, raw_sp)
            if resolved_sp is None:
                rep.missing_reference_paths.append({"voice_id": tn.id, "field": "project.tuning.scl_path", "path": raw_sp})
                rep.warnings.append(f"Project tuning `{tn.id}` references missing Scala file `{raw_sp}`")
            elif Path(raw_sp).is_absolute() or not _is_relative_under(resolved_sp, pdir):
                rep.external_reference_paths.append({"voice_id": tn.id, "field": "project.tuning.scl_path", "path": raw_sp})

    wasm_synths, wasm_fxs = _collect_used_wasm_ids(graph)
    local_wasm = pdir / "wasm"
    for cid in wasm_synths:
        if not (local_wasm / cid / "cartridge.json").is_file():
            rep.unbundled_wasm_synths.append(cid)
    local_wfx = pdir / "wasm_fx"
    for cid in wasm_fxs:
        if not (local_wfx / cid / "cartridge.json").is_file():
            rep.unbundled_wasm_fx.append(cid)

    return rep


@dataclass
class ProjectBundleResult:
    project_dir: str
    assets_copied: int = 0
    paths_relativized: int = 0
    wasm_bundled: list[str] = field(default_factory=list)
    wasm_fx_bundled: list[str] = field(default_factory=list)
    manifest_path: str = ""
    zip_path: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_dir": self.project_dir,
            "assets_copied": self.assets_copied,
            "paths_relativized": self.paths_relativized,
            "wasm_bundled": list(self.wasm_bundled),
            "wasm_fx_bundled": list(self.wasm_fx_bundled),
            "manifest_path": self.manifest_path,
            "zip_path": self.zip_path,
            "warnings": list(self.warnings),
        }


def _copy_cartridge_dir(src_dir: Path, dst_dir: Path, *, expected_wasm_sha: str, expected_manifest_sha: str, is_fx: bool) -> bool:
    """Copy a validated cartridge directory into `dst_dir` idempotently. Returns True if newly copied/updated."""
    if dst_dir.is_dir() and (dst_dir / "cartridge.json").is_file():
        try:
            existing = load_fx_cartridge(dst_dir) if is_fx else load_cartridge(dst_dir)
            if existing.wasm_sha256 == expected_wasm_sha and existing.manifest_sha256 == expected_manifest_sha:
                return False
        except Exception:
            pass
        shutil.rmtree(dst_dir)
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_dir, dst_dir)
    return True


def _write_json_atomic(path: Path, obj: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _export_bundle_zip(project_dir: Path, zip_out: Path) -> Path:
    zip_out.parent.mkdir(parents=True, exist_ok=True)
    include_files = ("studio.json", "bundle_manifest.json")
    include_dirs = ("audio", "assets", "wasm", "wasm_fx")
    with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fn in include_files:
            fp = project_dir / fn
            if fp.is_file():
                zf.write(fp, arcname=fn)
        for dname in include_dirs:
            dp = project_dir / dname
            if not dp.is_dir():
                continue
            for item in sorted(dp.rglob("*")):
                if item.is_file() and not item.name.endswith(".tmp"):
                    rel = item.relative_to(project_dir).as_posix()
                    zf.write(item, arcname=rel)
    return zip_out


def bundle_project(
    project_dir: Path | str,
    graph: ProvenanceGraph,
    *,
    export_zip: bool = False,
    zip_path: Path | str | None = None,
    wasm_search_roots: Sequence[Path | str] | None = None,
    wasm_fx_search_dirs: Sequence[Path | str] | None = None,
) -> ProjectBundleResult:
    """Freeze all external reference audio clips and used WASM synth/FX cartridges into `project_dir`.

    Idempotent: re-running on an already bundled project performs 0 redundant copies or graph mutations.
    """
    pdir = Path(project_dir).expanduser().resolve()
    pdir.mkdir(parents=True, exist_ok=True)
    res = ProjectBundleResult(project_dir=str(pdir))

    assets_dir = pdir / "assets"
    manifest_assets: list[dict[str, str]] = []
    seen_manifest_assets: set[str] = set()

    # 1. Bundle & relativize `reference_audio_path` on all `voice` nodes
    for vn in list(graph.nodes(kind="voice")):
        if vn.is_derived:
            continue
        vp = vn.payload_copy()
        changed = False

        def _process_ref(raw_ref: str) -> str:
            nonlocal changed
            resolved = _resolve_ref_file(pdir, raw_ref)
            if resolved is None:
                res.warnings.append(f"Voice `{vn.id}`: missing reference audio `{raw_ref}` (left untouched)")
                return raw_ref
            sha = _sha256_file(resolved)
            # Already inside project (`audio/` or `assets/`) -> just normalize to POSIX relative path!
            if _is_relative_under(resolved, pdir):
                rel_posix = resolved.relative_to(pdir).as_posix()
                if rel_posix not in seen_manifest_assets:
                    seen_manifest_assets.add(rel_posix)
                    manifest_assets.append({"path": rel_posix, "sha256": sha})
                if raw_ref != rel_posix:
                    res.paths_relativized += 1
                    changed = True
                return rel_posix
            # External file -> copy deduplicated into `project/assets/<sha12>_<basename>`!
            dst_name = f"{sha[:12]}_{_safe_basename(resolved.name)}"
            dst_path = assets_dir / dst_name
            if not dst_path.is_file() or _sha256_file(dst_path) != sha:
                assets_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved, dst_path)
                res.assets_copied += 1
            rel_posix = f"assets/{dst_name}"
            if rel_posix not in seen_manifest_assets:
                seen_manifest_assets.add(rel_posix)
                manifest_assets.append({"path": rel_posix, "sha256": sha})
            if raw_ref != rel_posix:
                res.paths_relativized += 1
                changed = True
            return rel_posix

        r0 = str(vp.get("reference_audio_path") or "").strip()
        if r0:
            vp["reference_audio_path"] = _process_ref(r0)
        dp = vp.get("default_params")
        if isinstance(dp, dict):
            r1 = str(dp.get("reference_audio_path") or "").strip()
            if r1:
                dp["reference_audio_path"] = _process_ref(r1)
            t_dict = dp.get("tuning")
            if isinstance(t_dict, dict):
                scl_p = str(t_dict.get("scl_path") or "").strip()
                if scl_p:
                    t_dict["scl_path"] = _process_ref(scl_p)

        if changed:
            graph.update_node(vn.id, vp)

    # 1b. Bundle & relativize optional project-level `#tuning` `scl_path` (`SPEC-069`)
    for tn in list(graph.nodes(kind="text")):
        if str(tn.payload.get("role") or "").strip().lower() != "tuning":
            continue
        raw_t = str(tn.payload.get("value") or "").strip()
        if not raw_t:
            continue
        try:
            t_obj = json.loads(raw_t)
        except Exception:
            continue
        if isinstance(t_obj, dict) and str(t_obj.get("scl_path") or "").strip():
            raw_sp = str(t_obj["scl_path"]).strip()
            resolved_sp = _resolve_ref_file(pdir, raw_sp)
            if resolved_sp is not None:
                sha_sp = _sha256_file(resolved_sp)
                if _is_relative_under(resolved_sp, pdir):
                    rel_sp = resolved_sp.relative_to(pdir).as_posix()
                else:
                    dst_sp = assets_dir / f"{sha_sp[:12]}_{_safe_basename(resolved_sp.name)}"
                    if not dst_sp.is_file() or _sha256_file(dst_sp) != sha_sp:
                        assets_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(resolved_sp, dst_sp)
                        res.assets_copied += 1
                    rel_sp = f"assets/{dst_sp.name}"
                if rel_sp not in seen_manifest_assets:
                    seen_manifest_assets.add(rel_sp)
                    manifest_assets.append({"path": rel_sp, "sha256": sha_sp})
                if rel_sp != raw_sp:
                    t_obj["scl_path"] = rel_sp
                    tp = tn.payload_copy()
                    tp["value"] = json.dumps(t_obj, sort_keys=True, separators=(",", ":"))
                    graph.update_node(tn.id, tp)
                    res.paths_relativized += 1

    # 2. Bundle used WASM synth cartridges into `project/wasm/<id>/`
    wasm_synths, wasm_fxs = _collect_used_wasm_ids(graph)
    synth_roots: list[Path] = [pdir / "wasm"]
    synth_roots.extend(
        Path(r).expanduser() for r in (wasm_search_roots if wasm_search_roots is not None else default_wasm_search_roots())
    )
    manifest_synths: list[dict[str, str]] = []
    for cid in wasm_synths:
        try:
            cart = resolve_cartridge(cid, search_roots=synth_roots)
        except Exception as exc:
            res.warnings.append(f"WASM synth `{cid}` could not be resolved for bundling: {exc}")
            continue
        dst_dir = pdir / "wasm" / cart.id
        if _copy_cartridge_dir(
            cart.cartridge_dir,
            dst_dir,
            expected_wasm_sha=cart.wasm_sha256,
            expected_manifest_sha=cart.manifest_sha256,
            is_fx=False,
        ):
            res.wasm_bundled.append(cart.id)
        manifest_synths.append({"id": cart.id, "wasm_sha256": cart.wasm_sha256, "path": f"wasm/{cart.id}"})

    # 3. Bundle used WASM FX cartridges into `project/wasm_fx/<id>/`
    fx_dirs: list[Path] = [pdir / "wasm_fx"]
    fx_dirs.extend(
        Path(d).expanduser() for d in (wasm_fx_search_dirs if wasm_fx_search_dirs is not None else default_wasm_fx_search_dirs())
    )
    manifest_fxs: list[dict[str, str]] = []
    for cid in wasm_fxs:
        try:
            cart_fx = resolve_fx_cartridge(cid, search_dirs=fx_dirs)
        except Exception as exc:
            res.warnings.append(f"WASM FX `{cid}` could not be resolved for bundling: {exc}")
            continue
        dst_dir = pdir / "wasm_fx" / cart_fx.id
        if _copy_cartridge_dir(
            cart_fx.cartridge_dir,
            dst_dir,
            expected_wasm_sha=cart_fx.wasm_sha256,
            expected_manifest_sha=cart_fx.manifest_sha256,
            is_fx=True,
        ):
            res.wasm_fx_bundled.append(cart_fx.id)
        manifest_fxs.append({"id": cart_fx.id, "wasm_sha256": cart_fx.wasm_sha256, "path": f"wasm_fx/{cart_fx.id}"})

    # 4. Write `bundle_manifest.json` (and persist updated `studio.json` before optional zip)
    graph.save_json(pdir / "studio.json")
    audio_dir = pdir / "audio"
    audio_count = sum(1 for f in audio_dir.glob("*.wav")) if audio_dir.is_dir() else 0
    manifest_path = pdir / "bundle_manifest.json"
    _write_json_atomic(
        manifest_path,
        {
            "format": "super-studio-bundle/v1",
            "schema_version": SCHEMA_VERSION,
            "bundled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "audio_blobs_count": audio_count,
            "assets": manifest_assets,
            "wasm_synths": manifest_synths,
            "wasm_fx": manifest_fxs,
            "warnings": list(res.warnings),
        },
    )
    res.manifest_path = str(manifest_path)

    # 5. Optional portable `.zip` archive
    if export_zip or zip_path is not None:
        z_out = (
            Path(zip_path).expanduser().resolve()
            if zip_path is not None
            else (pdir / f"{pdir.name}_bundle.zip")
        )
        _export_bundle_zip(pdir, z_out)
        res.zip_path = str(z_out)

    return res
