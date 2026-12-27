"""Cross-Project Asset Discovery & Provenance-Tagged Import (`SPEC-083` / `WRK-090`).

Lets musicians pull reusable Phrases, Voices, Audio Takes (`realization`), FX Chains,
Curves, or Text nodes from any other Super Studio project into the active project:
  - Copies all required local audio / `.scl` files into the target project (`audio/` / `assets/`)
  - Clones private `phrase.automations` curves cleanly with remapped IDs
  - Stamps `node.metadata["imported_from"] = {"project", "project_name", "node_id", "node_name"}`
  - Executes atomically inside one Undo step on `target_graph` without touching the source project
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path
import shutil
from typing import Any

from core import ProvenanceGraph
from core.models import Node
from .project_io import default_projects_root, resolve_open_project_dir

IMPORTABLE_KINDS: tuple[str, ...] = ("phrase", "voice", "realization", "fx_chain", "curve", "text")


def _resolve_source_dir(source_ref: Path | str) -> Path:
    raw = str(source_ref or "").strip()
    if not raw:
        raise ValueError("Source project name or path must not be empty")
    cand = Path(raw).expanduser()
    if cand.is_dir() and (cand / "studio.json").is_file():
        return cand.resolve()
    # Try under default projects root (including `sketches/<slug>`)
    root = default_projects_root()
    for sub in (root / raw, root / "sketches" / raw):
        if sub.is_dir() and (sub / "studio.json").is_file():
            return sub.resolve()
    return resolve_open_project_dir(raw, projects_root=root)


def _source_display_name(graph: ProvenanceGraph, src_dir: Path) -> str:
    try:
        tn = graph.get_tag_node("project.title")
        if tn is not None and tn.kind == "text":
            v = str(tn.payload.get("value") or "").strip()
            if v:
                return v
    except Exception:
        pass
    return src_dir.name


def _summarize_asset(node: Node) -> str:
    pl = node.payload
    if node.kind == "phrase":
        n_notes = len(pl.get("notes") or ())
        lb = pl.get("length_bars", "?")
        ts = str(pl.get("time_sig") or "4/4")
        ts_s = f" {ts}" if ts != "4/4" else ""
        return f"{lb}b{ts_s} · {n_notes} notes"
    if node.kind == "voice":
        eng = str(pl.get("engine_id") or "")
        mref = str(pl.get("model_ref") or "")
        return f"{eng}:{mref}" if mref else eng or "voice"
    if node.kind == "realization":
        dur = pl.get("duration_sec")
        dur_s = f"{float(dur):.1f}s" if dur is not None else "audio"
        return f"{dur_s} WAV"
    if node.kind == "fx_chain":
        mods = [str(m.get("type", "")) for m in (pl.get("modules") or ()) if m.get("enabled", True)]
        return f"{len(mods)} FX: {', '.join(mods[:3])}" if mods else "empty FX"
    if node.kind == "curve":
        pts = len(pl.get("points") or ())
        return f"{pts} pts ({pl.get('unit') or 'norm'})"
    if node.kind == "text":
        val = str(pl.get("value") or "").strip().replace("\n", " ")
        return (val[:34] + "…") if len(val) > 35 else (val or "(empty)")
    return node.kind


def list_project_assets(
    source_ref: Path | str,
    *,
    kind: str | None = None,
) -> dict[str, Any]:
    """Read-only inspection of importable assets inside another Super Studio project (`SPEC-083`)."""
    src_dir = _resolve_source_dir(source_ref)
    g = ProvenanceGraph.load_json(src_dir / "studio.json")
    proj_name = _source_display_name(g, src_dir)
    kind_f = (kind or "").strip().lower()
    if kind_f and kind_f not in ("all", *IMPORTABLE_KINDS):
        raise ValueError(f"Unsupported asset kind `{kind}` (expected one of {', '.join(IMPORTABLE_KINDS)})")

    # Skip internal private `fx_chain` nodes that have neither a name nor modules, and private untitled `text` chord recipes
    items: list[dict[str, Any]] = []
    kind_order = {k: i for i, k in enumerate(IMPORTABLE_KINDS)}
    for n in g.nodes():
        if n.kind not in IMPORTABLE_KINDS:
            continue
        if kind_f and kind_f != "all" and n.kind != kind_f:
            continue
        if n.kind == "realization":
            sha = str(n.payload.get("audio_sha256") or "").strip()
            if not sha or bool(n.payload.get("pending")):
                continue
        elif n.kind == "fx_chain":
            if not n.name.strip() and not (n.payload.get("modules") or ()):
                continue
        elif n.kind == "text":
            role = str(n.payload.get("role") or "").lower()
            if role in ("chord_progression", "chords") and not n.name.strip():
                continue
        disp = n.name.strip() or n.label.strip() or n.id
        items.append({
            "id": n.id,
            "kind": n.kind,
            "name": disp,
            "summary": _summarize_asset(n),
            "is_derived": bool(n.is_derived),
        })
    items.sort(key=lambda it: (kind_order.get(it["kind"], 9), it["name"].lower(), it["id"]))
    return {
        "source_dir": str(src_dir),
        "project": src_dir.name,
        "project_name": proj_name,
        "assets": items,
    }


def _resolve_existing_file(raw_path: str, src_dir: Path) -> Path | None:
    s = str(raw_path or "").strip()
    if not s:
        return None
    p = Path(s).expanduser()
    if p.is_file():
        return p.resolve()
    rel = (src_dir / s).resolve()
    if rel.is_file():
        return rel
    return None


def _copy_asset_file(src_file: Path, target_project_dir: Path, *, subdir: str = "audio") -> str:
    """Copy `src_file` content-addressed into `target_project_dir/<subdir>/` and return relative path."""
    dest_dir = target_project_dir / subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(src_file.read_bytes()).hexdigest()[:24]
    ext = src_file.suffix.lower() or ".bin"
    dest = dest_dir / f"imp_{h}{ext}"
    if not dest.is_file():
        shutil.copy2(src_file, dest)
    return f"{subdir}/{dest.name}"


def _unique_import_name(graph: ProvenanceGraph, base: str, kind: str) -> str:
    clean = (base or "").strip() or f"Imported {kind}"
    existing = {(n.name or "").strip().lower() for n in graph.nodes(kind=kind) if n.name}
    if clean.lower() not in existing:
        return clean
    i = 2
    while f"{clean} ({i})".lower() in existing:
        i += 1
    return f"{clean} ({i})"


def import_node_from_project(
    target_graph: ProvenanceGraph,
    target_project_dir: Path,
    source_ref: Path | str,
    source_node_id: str,
    *,
    custom_name: str | None = None,
) -> dict[str, Any]:
    """Copy a node (+ required audio/`.scl`/curve assets) from another project with a `imported_from` provenance tag (`SPEC-083`)."""
    src_dir = _resolve_source_dir(source_ref)
    if src_dir.resolve() == target_project_dir.resolve():
        raise ValueError("Source project is the current active project (use `node.duplicate` instead)")
    src_graph = ProvenanceGraph.load_json(src_dir / "studio.json")
    if source_node_id not in src_graph:
        raise KeyError(f"Node `{source_node_id}` not found in project `{src_dir.name}`")
    src_node = src_graph.get(source_node_id)
    if src_node.kind not in IMPORTABLE_KINDS:
        raise ValueError(f"Cannot import node kind `{src_node.kind}` (supported: {', '.join(IMPORTABLE_KINDS)})")

    proj_slug = src_dir.name
    proj_name = _source_display_name(src_graph, src_dir)
    src_disp = src_node.name.strip() or src_node.label.strip() or src_node.id
    imp_meta = {
        "project": proj_slug,
        "project_name": proj_name,
        "node_id": src_node.id,
        "node_name": src_disp,
    }

    payload = deepcopy(src_node.payload)
    copied_files: list[str] = []

    # Copy any external/project-local files before mutating `target_graph` (fail-closed!)
    if src_node.kind == "realization":
        sha = str(payload.get("audio_sha256") or "").strip()
        src_wav = (src_dir / "audio" / f"{sha}.wav") if sha else None
        if src_wav is None or not src_wav.is_file():
            src_wav = _resolve_existing_file(str(payload.get("audio_path") or ""), src_dir)
        if src_wav is None or not src_wav.is_file():
            raise FileNotFoundError(f"Audio file for `{src_node.id}` not found (`audio/{sha}.wav`)")
        dest_dir = target_project_dir / "audio"
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_sha = sha or hashlib.sha256(src_wav.read_bytes()).hexdigest()
        dest_wav = dest_dir / f"{final_sha}.wav"
        if not dest_wav.is_file():
            shutil.copy2(src_wav, dest_wav)
        payload["audio_sha256"] = final_sha
        payload.pop("pending", None)
        copied_files.append(f"audio/{dest_wav.name}")
    elif src_node.kind == "voice":
        # Copy optional timbre reference, sampler WAV, or Scala `.scl` tuning file if local to source project
        tref = str(payload.get("timbre_ref") or "").strip()
        if tref:
            sf = _resolve_existing_file(tref, src_dir)
            if sf is not None and src_dir in sf.parents:
                new_rel = _copy_asset_file(sf, target_project_dir, subdir="audio")
                payload["timbre_ref"] = new_rel
                copied_files.append(new_rel)
        samp = payload.get("sampler")
        if isinstance(samp, dict):
            sap = str(samp.get("source_audio_path") or "").strip()
            sf = _resolve_existing_file(sap, src_dir) if sap else None
            if sf is not None:
                new_rel = _copy_asset_file(sf, target_project_dir, subdir="audio")
                samp["source_audio_path"] = new_rel
                samp.pop("source_take_id", None)
                copied_files.append(new_rel)
        tun = payload.get("tuning")
        if isinstance(tun, dict):
            scl = str(tun.get("scl_path") or "").strip()
            sf = _resolve_existing_file(scl, src_dir) if scl else None
            if sf is not None and src_dir in sf.parents:
                new_rel = _copy_asset_file(sf, target_project_dir, subdir="assets")
                tun["scl_path"] = new_rel
                copied_files.append(new_rel)

    new_name = _unique_import_name(target_graph, custom_name or src_disp, src_node.kind)
    if src_node.kind in ("phrase", "voice", "curve", "fx_chain") and "name" in payload:
        payload["name"] = new_name

    # Perform all graph mutations inside ONE atomic Undo snapshot!
    target_graph._push_undo()
    cloned_aux_ids: list[str] = []
    try:
        if src_node.kind == "phrase" and isinstance(payload.get("automations"), list):
            new_autos: list[dict[str, Any]] = []
            for au in payload["automations"]:
                if not isinstance(au, dict):
                    continue
                au_copy = deepcopy(au)
                cid = str(au_copy.get("curve_node_id") or "").strip()
                if cid and cid in src_graph and src_graph.get(cid).kind == "curve":
                    sc = src_graph.get(cid)
                    c_node = target_graph.create_node(
                        "curve",
                        deepcopy(sc.payload),
                        name=sc.name,
                        label=sc.label,
                        metadata={**deepcopy(sc.metadata), "imported_from": dict(imp_meta)},
                        _record_undo=False,
                    )
                    au_copy["curve_node_id"] = c_node.id
                    cloned_aux_ids.append(c_node.id)
                new_autos.append(au_copy)
            payload["automations"] = new_autos

        meta_new = deepcopy(src_node.metadata) if isinstance(src_node.metadata, dict) else {}
        meta_new.pop("mask_phrase_id", None)
        meta_new["imported_from"] = dict(imp_meta)

        created = target_graph.create_node(
            src_node.kind,
            payload,
            name=new_name,
            label=f"↖ {proj_slug} · {new_name}",
            metadata=meta_new,
            _record_undo=False,
        )
    except Exception:
        # Roll back partial snapshot on any error
        target_graph.undo()
        raise

    return {
        "node": created,
        "imported_from": imp_meta,
        "copied_files": copied_files,
        "cloned_aux_ids": cloned_aux_ids,
    }
