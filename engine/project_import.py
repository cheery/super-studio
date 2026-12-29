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
from core.kinds import canonical_decimal_str
from core.models import Derivation, Node, ThawOrigin, compute_content_hash, normalize_inputs
from .project_io import default_projects_root, resolve_open_project_dir

IMPORTABLE_KINDS: tuple[str, ...] = ("phrase", "voice", "realization", "fx_chain", "curve", "text")
AUDIBLE_IMPORT_KINDS: tuple[str, ...] = ("phrase", "voice", "realization", "fx_chain")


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
    src_bpm, src_key = _read_source_bpm_key(g)
    return {
        "source_dir": str(src_dir),
        "project": src_dir.name,
        "project_name": proj_name,
        "bpm": canonical_decimal_str(src_bpm),
        "key": src_key,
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


def _clone_phrase_into_target(
    src_graph: ProvenanceGraph,
    src_phrase: Node,
    target_graph: ProvenanceGraph,
    *,
    proj_slug: str,
    proj_name: str,
    src_bpm_str: str = "",
    src_key_str: str = "",
    custom_name: str | None = None,
    _memo: dict[str, Node] | None = None,
    _visiting: set[str] | None = None,
    _is_dependency: bool = False,
) -> tuple[Node, list[str]]:
    """Clone a `phrase` (+ private `automations` curves & live `phrase.*` derivation subgraph, `BUG-112`) without pushing Undo."""
    memo = _memo if _memo is not None else {}
    visiting = _visiting if _visiting is not None else set()
    if _is_dependency and src_phrase.id in memo:
        return memo[src_phrase.id], []

    src_disp = src_phrase.name.strip() or src_phrase.label.strip() or src_phrase.id
    imp_meta: dict[str, Any] = {
        "project": proj_slug,
        "project_name": proj_name,
        "node_id": src_phrase.id,
        "node_name": src_disp,
    }
    if src_bpm_str:
        imp_meta["bpm"] = src_bpm_str
    if src_key_str:
        imp_meta["key"] = src_key_str
    payload = deepcopy(src_phrase.payload)
    # Inline external `lyrics_node_id` text and strip dangling source-project reference (`BUG-097`)
    lyr_nid = str(payload.pop("lyrics_node_id", "") or "").strip()
    if lyr_nid and lyr_nid in src_graph and src_graph.get(lyr_nid).kind == "text":
        if not str(payload.get("lyrics") or "").strip():
            payload["lyrics"] = src_graph.get(lyr_nid).as_text()
    new_name = _unique_import_name(target_graph, custom_name or src_disp, "phrase")
    if "name" in payload:
        payload["name"] = new_name

    cloned_aux: list[str] = []
    if isinstance(payload.get("automations"), list):
        new_autos: list[dict[str, Any]] = []
        for au in payload["automations"]:
            if not isinstance(au, dict):
                continue
            au_copy = deepcopy(au)
            cid = str(au_copy.get("curve_node_id") or "").strip()
            if cid and cid in src_graph and src_graph.get(cid).kind == "curve":
                sc = src_graph.get(cid)
                c_imp: dict[str, Any] = {
                    "project": proj_slug,
                    "project_name": proj_name,
                    "node_id": sc.id,
                    "node_name": sc.name.strip() or sc.label.strip() or sc.id,
                }
                if src_bpm_str:
                    c_imp["bpm"] = src_bpm_str
                if src_key_str:
                    c_imp["key"] = src_key_str
                c_node = target_graph.create_node(
                    "curve",
                    deepcopy(sc.payload),
                    name=sc.name,
                    label=sc.label,
                    metadata={**deepcopy(sc.metadata), "imported_from": c_imp},
                    _record_undo=False,
                )
                au_copy["curve_node_id"] = c_node.id
                cloned_aux.append(c_node.id)
            new_autos.append(au_copy)
        payload["automations"] = new_autos

    meta_new = deepcopy(src_phrase.metadata) if isinstance(src_phrase.metadata, dict) else {}
    meta_new.pop("mask_phrase_id", None)
    if str(meta_new.get("cp_ref_phrase_id") or "") not in ("", "auto", "self"):
        meta_new.pop("cp_ref_phrase_id", None)
    meta_new["imported_from"] = dict(imp_meta)

    # Preserve live `phrase.*` derivations (e.g. `phrase.chords`, `phrase.arrange`, `phrase.euclidean`, `BUG-112`)
    # by cloning upstream `text`/`decimal`/`phrase` inputs & remapping `#project.key` and `blocks` IDs atomically!
    orig = src_phrase.origin
    if (
        isinstance(orig, Derivation)
        and str(orig.command or "").startswith("phrase.")
        and src_phrase.id not in visiting
    ):
        visiting.add(src_phrase.id)
        try:
            src_key_tag = src_graph.get_tag_node("project.key")
            src_key_tag_id = src_key_tag.id if src_key_tag is not None else ""
            dst_key_tag = target_graph.get_tag_node("project.key")
            remapped: dict[str, list[str]] = {}
            bound_dst_key = False
            can_derive = True

            for slot, raw_ids in orig.inputs.items():
                id_list = [str(x).strip() for x in (raw_ids if isinstance(raw_ids, (list, tuple)) else (raw_ids,)) if str(x).strip()]
                mapped_ids: list[str] = []
                for uid in id_list:
                    if slot == "key" and (uid == src_key_tag_id or uid == "key") and dst_key_tag is not None:
                        mapped_ids.append(dst_key_tag.id)
                        bound_dst_key = True
                        continue
                    if uid in memo:
                        mapped_ids.append(memo[uid].id)
                        continue
                    if uid not in src_graph:
                        can_derive = False
                        break
                    up = src_graph.get(uid)
                    if up.kind == "phrase":
                        if uid in visiting:
                            can_derive = False
                            break
                        existing_up = _find_already_imported_phrase(target_graph, proj_slug, uid)
                        if existing_up is not None:
                            memo[uid] = existing_up
                            mapped_ids.append(existing_up.id)
                        else:
                            sub_node, sub_aux = _clone_phrase_into_target(
                                src_graph,
                                up,
                                target_graph,
                                proj_slug=proj_slug,
                                proj_name=proj_name,
                                src_bpm_str=src_bpm_str,
                                src_key_str=src_key_str,
                                _memo=memo,
                                _visiting=visiting,
                                _is_dependency=True,
                            )
                            memo[uid] = sub_node
                            cloned_aux.append(sub_node.id)
                            cloned_aux.extend(sub_aux)
                            mapped_ids.append(sub_node.id)
                    elif up.kind in ("text", "decimal"):
                        up_disp = up.name.strip() or up.label.strip() or up.id
                        up_imp: dict[str, Any] = {
                            "project": proj_slug,
                            "project_name": proj_name,
                            "node_id": up.id,
                            "node_name": up_disp,
                        }
                        if src_bpm_str:
                            up_imp["bpm"] = src_bpm_str
                        if src_key_str:
                            up_imp["key"] = src_key_str
                        up_name = _unique_import_name(target_graph, up.name, up.kind) if up.name.strip() else ""
                        up_meta = deepcopy(up.metadata) if isinstance(up.metadata, dict) else {}
                        up_meta["imported_from"] = up_imp
                        up_clone = target_graph.create_node(
                            up.kind,
                            deepcopy(up.payload),
                            name=up_name,
                            label=up.label or up_disp,
                            metadata=up_meta,
                            _record_undo=False,
                        )
                        memo[uid] = up_clone
                        cloned_aux.append(up_clone.id)
                        mapped_ids.append(up_clone.id)
                    else:
                        can_derive = False
                        break
                if not can_derive:
                    break
                if mapped_ids:
                    remapped[slot] = mapped_ids

            if can_derive:
                new_params = deepcopy(orig.params)
                if orig.command == "phrase.arrange" and isinstance(new_params.get("blocks"), list):
                    for blk in new_params["blocks"]:
                        if not isinstance(blk, dict):
                            continue
                        bpid = str(blk.get("phrase_id") or "").strip()
                        if bpid in memo:
                            blk["phrase_id"] = memo[bpid].id
                        for fx_m in blk.get("fx") or ():
                            if isinstance(fx_m, dict) and isinstance(fx_m.get("params"), dict):
                                fpid = str(fx_m["params"].get("phrase_id") or "").strip()
                                if fpid in memo:
                                    fx_m["params"]["phrase_id"] = memo[fpid].id

                # Record source key hash if target `#project.key` differs so Roman-numeral derivations show honest `STALE`
                rec_hashes: dict[str, tuple[str, ...]] | None = None
                if bound_dst_key and dst_key_tag is not None and src_key_str:
                    dst_key_val = str(dst_key_tag.payload.get("value") or "").strip()
                    if dst_key_val and src_key_str.strip().lower() != dst_key_val.lower():
                        rec_hashes = target_graph._resolve_input_hashes(normalize_inputs(remapped))
                        src_key_pl = dst_key_tag.payload_copy()
                        src_key_pl["value"] = src_key_str.strip()
                        rec_hashes["key"] = (compute_content_hash("text", src_key_pl),)

                dup_match = target_graph.find_derived(
                    orig.command, remapped, output_key=orig.output_key, params=new_params
                )
                if dup_match is None:
                    created = target_graph.derive(
                        orig.command,
                        inputs=remapped,
                        kind="phrase",
                        payload=payload,
                        output_key=orig.output_key,
                        params=new_params,
                        name=new_name,
                        label=f"↖ {proj_slug} · {new_name}",
                        metadata=meta_new,
                        _record_undo=False,
                        _recorded_input_hashes=rec_hashes,
                    )
                    memo[src_phrase.id] = created
                    return created, cloned_aux
        finally:
            visiting.discard(src_phrase.id)

    created = target_graph.create_node(
        "phrase",
        payload,
        name=new_name,
        label=f"↖ {proj_slug} · {new_name}",
        metadata=meta_new,
        _record_undo=False,
    )
    memo[src_phrase.id] = created
    return created, cloned_aux


def _origin_input_ids(node: Node, slot: str) -> list[str]:
    org = node.origin
    if isinstance(org, Derivation) and isinstance(org.inputs, dict):
        vals = org.inputs.get(slot)
        if isinstance(vals, (list, tuple)):
            return [str(v).strip() for v in vals if str(v).strip()]
        if isinstance(vals, str) and vals.strip():
            return [vals.strip()]
    return []


def _find_source_phrase_of_realization(src_graph: ProvenanceGraph, rz_node: Node) -> Node | None:
    cand_ids: list[str] = []
    for slot in ("phrase", "phrase_id"):
        cand_ids.extend(_origin_input_ids(rz_node, slot))
    # Follow 1-hop `ThawOrigin` if the take itself was thawed from a derived take
    if isinstance(rz_node.origin, ThawOrigin) and rz_node.origin.source_node_id in src_graph:
        parent = src_graph.get(rz_node.origin.source_node_id)
        for slot in ("phrase", "phrase_id"):
            cand_ids.extend(_origin_input_ids(parent, slot))
    if isinstance(rz_node.metadata, dict):
        sp = str(rz_node.metadata.get("source_phrase_id") or "").strip()
        if sp:
            cand_ids.append(sp)
    # Also check any direct upstream `phrase` node in `src_graph`
    try:
        for uid in src_graph.upstream(rz_node.id, recursive=False, include_structural=True):
            if uid in src_graph and src_graph.get(uid).kind == "phrase":
                cand_ids.append(uid)
    except Exception:
        pass
    for pid in cand_ids:
        if pid in src_graph and src_graph.get(pid).kind == "phrase":
            return src_graph.get(pid)
    return None


def _prepare_voice_payload_and_copy_files(
    src_graph: ProvenanceGraph, src_voice: Node, src_dir: Path, target_project_dir: Path
) -> tuple[dict[str, Any], list[str]]:
    """Deep-copy `voice` payload, inline/strip source-project node refs (`BUG-097`), and copy local files."""
    payload = deepcopy(src_voice.payload)
    copied: list[str] = []

    # Inline `caption_node_id` text into `caption` and remove source-project node ID (`BUG-097`)
    cap_nid = str(payload.pop("caption_node_id", "") or "").strip()
    if cap_nid and cap_nid in src_graph and src_graph.get(cap_nid).kind == "text":
        if not str(payload.get("caption") or "").strip():
            payload["caption"] = src_graph.get(cap_nid).as_text()

    # Copy `timbre_ref_node_id` audio blob if present and remove source-project node ID (`BUG-097`)
    tref_nid = str(payload.pop("timbre_ref_node_id", "") or "").strip()
    if tref_nid and tref_nid in src_graph and src_graph.get(tref_nid).kind == "realization":
        tref_wav = _resolve_realization_wav(src_dir, src_graph.get(tref_nid))
        if tref_wav is not None:
            dest_dir = target_project_dir / "audio"
            dest_dir.mkdir(parents=True, exist_ok=True)
            tsha = str(src_graph.get(tref_nid).payload.get("audio_sha256") or "").strip()
            if tsha:
                dest_wav = dest_dir / f"{tsha}.wav"
                if not dest_wav.is_file():
                    shutil.copy2(tref_wav, dest_wav)
                payload["timbre_ref_sha"] = tsha
                copied.append(f"audio/{dest_wav.name}")
            else:
                new_rel = _copy_asset_file(tref_wav, target_project_dir, subdir="audio")
                payload["reference_audio_path"] = new_rel
                copied.append(new_rel)

    tref_sha = str(payload.get("timbre_ref_sha") or "").strip()
    if tref_sha:
        sf_sha = src_dir / "audio" / f"{tref_sha}.wav"
        if sf_sha.is_file():
            dest_dir = target_project_dir / "audio"
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_wav = dest_dir / f"{tref_sha}.wav"
            if not dest_wav.is_file():
                shutil.copy2(sf_sha, dest_wav)
            copied.append(f"audio/{dest_wav.name}")

    tref = str(payload.get("timbre_ref") or "").strip()
    if tref:
        sf = _resolve_existing_file(tref, src_dir)
        if sf is not None and src_dir in sf.parents:
            new_rel = _copy_asset_file(sf, target_project_dir, subdir="audio")
            payload["timbre_ref"] = new_rel
            copied.append(new_rel)
    samp = payload.get("sampler")
    if isinstance(samp, dict):
        sap = str(samp.get("source_audio_path") or "").strip()
        sf = _resolve_existing_file(sap, src_dir) if sap else None
        if sf is not None:
            new_rel = _copy_asset_file(sf, target_project_dir, subdir="audio")
            samp["source_audio_path"] = new_rel
            samp.pop("source_take_id", None)
            copied.append(new_rel)
    tun = payload.get("tuning")
    if isinstance(tun, dict):
        scl = str(tun.get("scl_path") or "").strip()
        sf = _resolve_existing_file(scl, src_dir) if scl else None
        if sf is not None and src_dir in sf.parents:
            new_rel = _copy_asset_file(sf, target_project_dir, subdir="assets")
            tun["scl_path"] = new_rel
            copied.append(new_rel)
    return payload, copied


def _find_already_imported_node(
    target_graph: ProvenanceGraph, kind: str, proj_slug: str, src_node_id: str
) -> Node | None:
    for n in target_graph.nodes(kind=kind):
        im = n.metadata.get("imported_from") if isinstance(n.metadata, dict) else None
        if isinstance(im, dict) and im.get("project") == proj_slug and im.get("node_id") == src_node_id:
            return n
    return None


def _find_source_voice_of_realization(src_graph: ProvenanceGraph, rz_node: Node) -> Node | None:
    cand_ids = _origin_input_ids(rz_node, "voice")
    if isinstance(rz_node.origin, ThawOrigin) and rz_node.origin.source_node_id in src_graph:
        cand_ids.extend(_origin_input_ids(src_graph.get(rz_node.origin.source_node_id), "voice"))
    for vid in cand_ids:
        if vid in src_graph and src_graph.get(vid).kind == "voice":
            return src_graph.get(vid)
    return None


def _find_source_lyrics_of_realization(src_graph: ProvenanceGraph, rz_node: Node) -> Node | None:
    cand_ids = _origin_input_ids(rz_node, "lyrics")
    for lid in cand_ids:
        if lid in src_graph and src_graph.get(lid).kind == "text":
            return src_graph.get(lid)
    return None


def _find_already_imported_phrase(target_graph: ProvenanceGraph, proj_slug: str, src_phrase_id: str) -> Node | None:
    return _find_already_imported_node(target_graph, "phrase", proj_slug, src_phrase_id)


def import_node_from_project(
    target_graph: ProvenanceGraph,
    target_project_dir: Path,
    source_ref: Path | str,
    source_node_id: str,
    *,
    custom_name: str | None = None,
    include_source_phrase: bool = True,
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
    src_bpm_val, src_key_str = _read_source_bpm_key(src_graph)
    src_bpm_str = canonical_decimal_str(src_bpm_val)
    src_disp = src_node.name.strip() or src_node.label.strip() or src_node.id
    imp_meta = {
        "project": proj_slug,
        "project_name": proj_name,
        "node_id": src_node.id,
        "node_name": src_disp,
        "bpm": src_bpm_str,
        "key": src_key_str,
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
        payload, v_files = _prepare_voice_payload_and_copy_files(src_graph, src_node, src_dir, target_project_dir)
        copied_files.extend(v_files)

    # Pre-copy companion voice files before pushing Undo when pulling a derived `realization` take!
    src_comp_phr: Node | None = None
    src_comp_voice: Node | None = None
    src_comp_lyrics: Node | None = None
    comp_voice_payload: dict[str, Any] | None = None
    if src_node.kind == "realization" and include_source_phrase:
        src_comp_phr = _find_source_phrase_of_realization(src_graph, src_node)
        src_comp_voice = _find_source_voice_of_realization(src_graph, src_node)
        src_comp_lyrics = _find_source_lyrics_of_realization(src_graph, src_node)
        if src_comp_voice is not None and _find_already_imported_node(target_graph, "voice", proj_slug, src_comp_voice.id) is None:
            comp_voice_payload, cv_files = _prepare_voice_payload_and_copy_files(src_graph, src_comp_voice, src_dir, target_project_dir)
            copied_files.extend(cv_files)

    new_name = _unique_import_name(target_graph, custom_name or src_disp, src_node.kind)
    if src_node.kind in ("phrase", "voice", "curve", "fx_chain") and "name" in payload:
        payload["name"] = new_name

    # Perform all graph mutations inside ONE atomic Undo snapshot!
    target_graph._push_undo()
    cloned_aux_ids: list[str] = []
    companion_phrase: Node | None = None
    companion_phrase_created = False
    companion_voice: Node | None = None
    companion_voice_created = False
    companion_lyrics: Node | None = None
    bpm_mismatch: tuple[str, str] | None = None
    try:
        if src_node.kind == "phrase":
            created, p_aux = _clone_phrase_into_target(
                src_graph,
                src_node,
                target_graph,
                proj_slug=proj_slug,
                proj_name=proj_name,
                src_bpm_str=src_bpm_str,
                src_key_str=src_key_str,
                custom_name=custom_name,
            )
            cloned_aux_ids.extend(p_aux)
        else:
            meta_new = deepcopy(src_node.metadata) if isinstance(src_node.metadata, dict) else {}
            meta_new.pop("mask_phrase_id", None)
            if str(meta_new.get("cp_ref_phrase_id") or "") not in ("", "auto", "self"):
                meta_new.pop("cp_ref_phrase_id", None)
            meta_new["imported_from"] = dict(imp_meta)

            # When pulling a `realization` take, also pull its source `phrase` + `voice` (+ optional `lyrics`)!
            if src_node.kind == "realization" and include_source_phrase:
                if src_comp_phr is not None:
                    existing_phr = _find_already_imported_phrase(target_graph, proj_slug, src_comp_phr.id)
                    if existing_phr is not None:
                        companion_phrase = existing_phr
                    else:
                        companion_phrase, p_aux = _clone_phrase_into_target(
                            src_graph,
                            src_comp_phr,
                            target_graph,
                            proj_slug=proj_slug,
                            proj_name=proj_name,
                            src_bpm_str=src_bpm_str,
                            src_key_str=src_key_str,
                        )
                        companion_phrase_created = True
                        cloned_aux_ids.append(companion_phrase.id)
                        cloned_aux_ids.extend(p_aux)
                    meta_new["source_phrase_id"] = companion_phrase.id

                if src_comp_voice is not None:
                    existing_v = _find_already_imported_node(target_graph, "voice", proj_slug, src_comp_voice.id)
                    if existing_v is not None:
                        companion_voice = existing_v
                    else:
                        v_disp = src_comp_voice.name.strip() or src_comp_voice.label.strip() or src_comp_voice.id
                        v_name = _unique_import_name(target_graph, v_disp, "voice")
                        v_pl = comp_voice_payload if comp_voice_payload is not None else deepcopy(src_comp_voice.payload)
                        if "name" in v_pl:
                            v_pl["name"] = v_name
                        v_imp = {
                            "project": proj_slug,
                            "project_name": proj_name,
                            "node_id": src_comp_voice.id,
                            "node_name": v_disp,
                            "bpm": src_bpm_str,
                            "key": src_key_str,
                        }
                        v_meta = deepcopy(src_comp_voice.metadata) if isinstance(src_comp_voice.metadata, dict) else {}
                        v_meta["imported_from"] = v_imp
                        companion_voice = target_graph.create_node(
                            "voice",
                            v_pl,
                            name=v_name,
                            label=f"↖ {proj_slug} · {v_name}",
                            metadata=v_meta,
                            _record_undo=False,
                        )
                        companion_voice_created = True
                        cloned_aux_ids.append(companion_voice.id)

                if src_comp_lyrics is not None:
                    existing_l = _find_already_imported_node(target_graph, "text", proj_slug, src_comp_lyrics.id)
                    if existing_l is not None:
                        companion_lyrics = existing_l
                    else:
                        l_disp = src_comp_lyrics.name.strip() or src_comp_lyrics.label.strip() or src_comp_lyrics.id
                        l_name = _unique_import_name(target_graph, l_disp, "text")
                        l_imp = {
                            "project": proj_slug,
                            "project_name": proj_name,
                            "node_id": src_comp_lyrics.id,
                            "node_name": l_disp,
                        }
                        l_meta = deepcopy(src_comp_lyrics.metadata) if isinstance(src_comp_lyrics.metadata, dict) else {}
                        l_meta["imported_from"] = l_imp
                        companion_lyrics = target_graph.create_node(
                            "text",
                            deepcopy(src_comp_lyrics.payload),
                            name=l_name,
                            label=f"↖ {proj_slug} · {l_name}",
                            metadata=l_meta,
                            _record_undo=False,
                        )
                        cloned_aux_ids.append(companion_lyrics.id)

            # If the source take is a live derived render (`audio.render.*`) and we have both `phrase` & `voice`,
            # create a REAL recomputable `Derivation` in `target_graph` bound to target `#project.bpm` & `#project.key`.
            # If source BPM != target BPM, record the source BPM hash in `recipe_hash` so the take is honestly `STALE`
            # until the musician clicks `↻ Recompute` (syncing to target BPM) or sets `#bpm` to the source BPM!
            created: Node | None = None
            bpm_mismatch: tuple[str, str] | None = None
            if (
                src_node.kind == "realization"
                and isinstance(src_node.origin, Derivation)
                and companion_phrase is not None
                and companion_voice is not None
            ):
                orig = src_node.origin
                remapped: dict[str, str | list[str]] = {
                    "phrase": companion_phrase.id,
                    "voice": companion_voice.id,
                }
                t_bpm = target_graph.get_tag_node("project.bpm")
                if t_bpm is not None:
                    remapped["bpm"] = t_bpm.id
                t_key = target_graph.get_tag_node("project.key")
                if t_key is not None and ("key" in orig.inputs or orig.command.startswith("audio.render.")):
                    remapped["key"] = t_key.id
                if companion_lyrics is not None:
                    remapped["lyrics"] = companion_lyrics.id
                comp_curve_ids = [
                    str(au.get("curve_node_id") or "").strip()
                    for au in (companion_phrase.payload.get("automations") or ())
                    if isinstance(au, dict) and str(au.get("curve_node_id") or "").strip() in target_graph
                ]
                if comp_curve_ids:
                    remapped["auto_curves"] = comp_curve_ids

                # Detect source vs target BPM mismatch so a 100 BPM WAV pulled into a 120 BPM song is honestly `STALE`!
                rec_hashes: dict[str, tuple[str, ...]] | None = None
                if t_bpm is not None:
                    src_bpm_val, _ = _read_source_bpm_key(src_graph)
                    try:
                        dst_bpm_val = float(t_bpm.payload.get("value", 120.0))
                    except Exception:
                        dst_bpm_val = 120.0
                    if abs(src_bpm_val - dst_bpm_val) > 1e-3:
                        src_bpm_str = canonical_decimal_str(src_bpm_val)
                        dst_bpm_str = canonical_decimal_str(dst_bpm_val)
                        bpm_mismatch = (src_bpm_str, dst_bpm_str)
                        rec_hashes = target_graph._resolve_input_hashes(normalize_inputs(remapped))
                        src_bpm_pl = t_bpm.payload_copy()
                        src_bpm_pl["value"] = src_bpm_str
                        rec_hashes["bpm"] = (compute_content_hash("decimal", src_bpm_pl),)

                # Avoid idempotent no-op if the user explicitly pulled a 2nd copy via `+ Again?`
                dup_match = target_graph.find_derived(
                    orig.command, remapped, output_key=orig.output_key, params=orig.params
                )
                if dup_match is None:
                    created = target_graph.derive(
                        orig.command,
                        inputs=remapped,
                        kind="realization",
                        payload=payload,
                        output_key=orig.output_key,
                        params=deepcopy(orig.params),
                        name=new_name,
                        label=f"↖ {proj_slug} · {new_name}",
                        metadata=meta_new,
                        _record_undo=False,
                        _recorded_input_hashes=rec_hashes,
                    )

            if created is None:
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
        "companion_phrase": companion_phrase,
        "companion_phrase_created": companion_phrase_created,
        "companion_voice": companion_voice,
        "companion_voice_created": companion_voice_created,
        "bpm_mismatch": bpm_mismatch,
    }


def _beats_per_bar_from_ts(ts: str) -> float:
    try:
        num_s, den_s = str(ts or "4/4").strip().split("/", 1)
        num, den = max(1, int(num_s)), max(1, int(den_s))
        return float(num) * (4.0 / float(den))
    except Exception:
        return 4.0


def _read_source_bpm_key(g: ProvenanceGraph) -> tuple[float, str]:
    bpm = 120.0
    key_s = "C major"
    try:
        bn = g.get_tag_node("project.bpm")
        if bn is not None:
            bpm = max(30.0, min(300.0, float(bn.payload.get("value", 120.0))))
    except Exception:
        pass
    try:
        kn = g.get_tag_node("project.key")
        if kn is not None:
            kv = str(kn.payload.get("value") or "").strip()
            if kv:
                key_s = kv
    except Exception:
        pass
    return bpm, key_s


def _resolve_realization_wav(src_dir: Path, node: Node) -> Path | None:
    sha = str(node.payload.get("audio_sha256") or "").strip()
    if sha:
        p = src_dir / "audio" / f"{sha}.wav"
        if p.is_file():
            return p
    return _resolve_existing_file(str(node.payload.get("audio_path") or ""), src_dir)


def _trim_fade_and_limit(audio: Any, sample_rate: int, max_sec: float) -> Any:
    import numpy as np
    from .audio_io import ensure_stereo_f32

    pcm = ensure_stereo_f32(audio)
    max_n = max(1, int(round(max(0.25, float(max_sec)) * int(sample_rate))))
    if len(pcm) > max_n:
        pcm = pcm[:max_n].copy()
        fade_n = min(len(pcm), int(round(0.03 * sample_rate)))
        if fade_n > 1:
            ramp = np.linspace(1.0, 0.0, fade_n, dtype=np.float32)[:, None]
            pcm[-fade_n:] *= ramp
    peak = float(np.max(np.abs(pcm))) if len(pcm) else 0.0
    if peak > 0.92:
        pcm = pcm * (0.92 / peak)
    return pcm.astype(np.float32, copy=False)


def _find_phrase_voice_or_take(
    src_graph: ProvenanceGraph, src_dir: Path, phrase_node: Node
) -> tuple[Node | None, Path | None]:
    """Find the best matching `voice` (or existing rendered WAV take) for `phrase_node` inside `src_graph`."""
    pid = phrase_node.id
    for tr in src_graph.nodes(kind="track"):
        lanes = {int(ln.get("index", i)): ln for i, ln in enumerate(tr.payload.get("lanes") or ()) if isinstance(ln, dict)}
        for cl in tr.payload.get("clips") or ():
            if not isinstance(cl, dict) or str(cl.get("source_node_id") or "") != pid:
                continue
            vid = str(cl.get("voice_node_id") or "").strip()
            if not vid:
                ln = lanes.get(int(cl.get("lane", 0)))
                vid = str((ln or {}).get("default_voice_id") or "").strip()
            if vid and vid in src_graph and src_graph.get(vid).kind == "voice":
                return src_graph.get(vid), None

    matched_voice: Node | None = None
    matched_wav: Path | None = None
    for rz in src_graph.nodes(kind="realization"):
        if pid not in _origin_input_ids(rz, "phrase") and pid not in _origin_input_ids(rz, "phrase_id"):
            continue
        vids = _origin_input_ids(rz, "voice")
        vid = vids[0] if vids else ""
        v_node = src_graph.get(vid) if (vid and vid in src_graph and src_graph.get(vid).kind == "voice") else None
        wav_p = _resolve_realization_wav(src_dir, rz)
        if v_node is not None:
            matched_voice = v_node
        if wav_p is not None and matched_wav is None:
            matched_wav = wav_p
        if matched_voice is not None and matched_wav is not None:
            break
    if matched_voice is not None or matched_wav is not None:
        return matched_voice, matched_wav

    notes = phrase_node.payload.get("notes") or ()
    pitches = [int(nt.get("pitch", 60)) for nt in notes if isinstance(nt, dict)]
    nm = (phrase_node.name or "").lower()
    looks_drum = bool(pitches) and all(35 <= p <= 81 for p in pitches) and any(
        w in nm for w in ("drum", "rim", "shaker", "kick", "snare", "perc", "groove", "hat", "bossa", "clave", "kit")
    )
    wasm_voices = [v for v in src_graph.nodes(kind="voice") if str(v.payload.get("engine_id") or "") == "wasm_synth"]
    if looks_drum:
        for v in wasm_voices:
            mref = str(v.payload.get("model_ref") or "").lower()
            if "drum" in mref or "perc" in mref or "shaker" in mref or "rim" in (v.name or "").lower():
                return v, None
    for v in wasm_voices:
        mref = str(v.payload.get("model_ref") or "").lower()
        if "drum" not in mref and "perc" not in mref:
            return v, None
    return (wasm_voices[0] if wasm_voices else None), None


def _render_notes_preview_pcm(
    notes: list[dict[str, Any]],
    *,
    length_bars: float,
    bpm: float,
    bpb: float,
    key_s: str,
    sample_rate: int,
    max_sec: float,
    voice: Node | None = None,
    src_dir: Path | None = None,
    wasm_engine: Any = None,
    fallback_cart_id: str = "gestate_epiano_v1",
) -> tuple[Any, str]:
    """Render `notes` through `voice`'s WASM cartridge (or clean guide fallback) within `max_sec`."""
    from .guide_synth import render_notes_to_guide
    from .protocol import RenderRequest, phrase_notes_to_guide_notes

    sec_per_beat = 60.0 / max(30.0, float(bpm))
    max_bars = max(1.0, float(max_sec) / max(0.25, float(bpb) * sec_per_beat))
    eff_bars = max(0.5, min(float(length_bars), max_bars))
    max_beat = eff_bars * float(bpb)
    clipped_notes = [dict(nt) for nt in notes if float(nt.get("start_beat", 0.0)) < max_beat]
    if not clipped_notes:
        clipped_notes = [dict(nt) for nt in notes[:16]]

    if wasm_engine is not None:
        cart_id = ""
        params: dict[str, Any] = {"skip_eval": True}
        v_label = "E-Piano"
        if voice is not None and str(voice.payload.get("engine_id") or "") == "wasm_synth":
            cart_id = str(voice.payload.get("model_ref") or "").strip()
            dp = deepcopy(voice.payload.get("default_params") or {})
            dp["skip_eval"] = True
            params = dp
            if src_dir is not None and isinstance(voice.payload.get("tuning"), dict):
                tun = deepcopy(voice.payload["tuning"])
                scl = str(tun.get("scl_path") or "").strip()
                if scl:
                    sf = _resolve_existing_file(scl, src_dir)
                    if sf is not None:
                        tun["scl_path"] = str(sf)
                params["tuning"] = tun
            v_label = voice.name.strip() or cart_id
        elif fallback_cart_id:
            cart_id = fallback_cart_id
            v_label = "Preview Synth"
        if cart_id:
            try:
                req = RenderRequest(
                    phrase_notes=clipped_notes,
                    length_bars=eff_bars,
                    beats_per_bar=float(bpb),
                    bpm=float(bpm),
                    key=key_s,
                    voice_name=v_label,
                    voice_role=str(voice.payload.get("role", "instrument")) if voice is not None else "instrument",
                    caption="",
                    model_ref=cart_id,
                    seed=42,
                    sample_rate=int(sample_rate),
                    params=params,
                )
                res = wasm_engine.render(req)
                if res.audio is not None and len(res.audio) > 0:
                    return _trim_fade_and_limit(res.audio, sample_rate, max_sec), v_label
            except Exception:
                pass

    gnotes, g_dur = phrase_notes_to_guide_notes(clipped_notes, bpm=bpm, length_bars=eff_bars, beats_per_bar=bpb)
    dur_sec = min(float(max_sec), max(0.6, float(g_dur) + 0.25))
    pcm = render_notes_to_guide(gnotes, dur_sec, sample_rate=sample_rate, sec_per_beat=sec_per_beat)
    return _trim_fade_and_limit(pcm, sample_rate, max_sec), "Guide Synth"


def render_import_asset_preview(
    source_ref: Path | str,
    source_node_id: str,
    *,
    sample_rate: int = 48000,
    max_sec: float = 10.0,
    wasm_engine: Any = None,
) -> dict[str, Any]:
    """Synthesize or load a fast, read-only audition clip for an importable asset before pulling it (`SPEC-083`)."""
    from .audio_io import read_audio_file
    from .mixer_dsp import process_fx_chain

    src_dir = _resolve_source_dir(source_ref)
    src_graph = ProvenanceGraph.load_json(src_dir / "studio.json")
    if source_node_id not in src_graph:
        raise KeyError(f"Node `{source_node_id}` not found in project `{src_dir.name}`")
    node = src_graph.get(source_node_id)
    if node.kind not in AUDIBLE_IMPORT_KINDS:
        raise ValueError(f"Asset kind `{node.kind}` has no audio preview")

    disp = node.name.strip() or node.label.strip() or node.id
    bpm, key_s = _read_source_bpm_key(src_graph)

    if node.kind == "realization":
        wav_p = _resolve_realization_wav(src_dir, node)
        if wav_p is None:
            raise FileNotFoundError(f"Audio WAV for `{node.id}` not found")
        pcm, _sr = read_audio_file(wav_p, target_sr=sample_rate)
        pcm = _trim_fade_and_limit(pcm, sample_rate, max_sec)
        dur = len(pcm) / float(sample_rate)
        return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} ({dur:.1f}s WAV)"}

    if node.kind == "phrase":
        notes = [dict(nt) for nt in (node.payload.get("notes") or ()) if isinstance(nt, dict)]
        if not notes:
            raise ValueError(f"Phrase `{disp}` has no notes to preview")
        bpb = _beats_per_bar_from_ts(str(node.payload.get("time_sig") or "4/4"))
        length_bars = max(1.0, float(node.payload.get("length_bars") or 2.0))
        v_node, existing_wav = _find_phrase_voice_or_take(src_graph, src_dir, node)
        if existing_wav is not None and (v_node is None or str(v_node.payload.get("engine_id") or "") != "wasm_synth"):
            pcm, _sr = read_audio_file(existing_wav, target_sr=sample_rate)
            pcm = _trim_fade_and_limit(pcm, sample_rate, max_sec)
            dur = len(pcm) / float(sample_rate)
            return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · rendered take ({dur:.1f}s)"}
        pitches = [int(nt.get("pitch", 60)) for nt in notes]
        nm_l = disp.lower()
        fb_cart = (
            "gestate_drums_v1"
            if (all(35 <= p <= 81 for p in pitches) and any(w in nm_l for w in ("drum", "rim", "shaker", "perc", "groove", "bossa", "clave")))
            else "gestate_epiano_v1"
        )
        pcm, v_lbl = _render_notes_preview_pcm(
            notes,
            length_bars=length_bars,
            bpm=bpm,
            bpb=bpb,
            key_s=key_s,
            sample_rate=sample_rate,
            max_sec=max_sec,
            voice=v_node,
            src_dir=src_dir,
            wasm_engine=wasm_engine,
            fallback_cart_id=fb_cart,
        )
        dur = len(pcm) / float(sample_rate)
        return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · {v_lbl} ({dur:.1f}s)"}

    if node.kind == "voice":
        eng_id = str(node.payload.get("engine_id") or "").strip()
        mref = str(node.payload.get("model_ref") or "").strip().lower()
        nm_l = disp.lower()
        if eng_id == "sampler":
            samp = node.payload.get("sampler") or {}
            sf = _resolve_existing_file(str(samp.get("source_audio_path") or ""), src_dir)
            if sf is not None:
                pcm, _sr = read_audio_file(sf, target_sr=sample_rate)
                pcm = _trim_fade_and_limit(pcm, sample_rate, min(6.0, max_sec))
                dur = len(pcm) / float(sample_rate)
                return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · sampler ({dur:.1f}s)"}
        if eng_id != "wasm_synth":
            for rz in src_graph.nodes(kind="realization"):
                if node.id in _origin_input_ids(rz, "voice"):
                    wp = _resolve_realization_wav(src_dir, rz)
                    if wp is not None:
                        pcm, _sr = read_audio_file(wp, target_sr=sample_rate)
                        pcm = _trim_fade_and_limit(pcm, sample_rate, min(8.0, max_sec))
                        dur = len(pcm) / float(sample_rate)
                        return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · take ({dur:.1f}s)"}
            tref = _resolve_existing_file(str(node.payload.get("timbre_ref") or ""), src_dir)
            if tref is not None:
                pcm, _sr = read_audio_file(tref, target_sr=sample_rate)
                pcm = _trim_fade_and_limit(pcm, sample_rate, min(6.0, max_sec))
                dur = len(pcm) / float(sample_rate)
                return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · ref ({dur:.1f}s)"}

        is_drum = False
        drum_pitches: list[int] = [36, 38, 42, 46]
        if eng_id == "wasm_synth" and wasm_engine is not None:
            try:
                cart = wasm_engine.load_cartridge(str(node.payload.get("model_ref") or ""))
                if cart is not None and cart.drum_map:
                    is_drum = True
                    ks = sorted(int(k) for k in cart.drum_map.keys())
                    drum_pitches = [
                        36 if 36 in cart.drum_map else ks[0],
                        38 if 38 in cart.drum_map else (ks[1] if len(ks) > 1 else ks[0]),
                        42 if 42 in cart.drum_map else (ks[2] if len(ks) > 2 else ks[0]),
                        49 if 49 in cart.drum_map else ks[-1],
                    ]
            except Exception:
                pass
        if is_drum or "drum" in mref or "perc" in mref:
            k_p, s_p, h_p, c_p = drum_pitches
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.45, "pitch": k_p, "velocity": 114},
                {"start_beat": 0.0, "dur_beats": 0.25, "pitch": h_p, "velocity": 84},
                {"start_beat": 0.5, "dur_beats": 0.25, "pitch": h_p, "velocity": 72},
                {"start_beat": 1.0, "dur_beats": 0.45, "pitch": s_p, "velocity": 112},
                {"start_beat": 1.5, "dur_beats": 0.25, "pitch": h_p, "velocity": 78},
                {"start_beat": 2.0, "dur_beats": 0.45, "pitch": k_p, "velocity": 114},
                {"start_beat": 2.5, "dur_beats": 0.45, "pitch": k_p, "velocity": 96},
                {"start_beat": 3.0, "dur_beats": 0.65, "pitch": s_p, "velocity": 114},
                {"start_beat": 3.0, "dur_beats": 0.90, "pitch": c_p, "velocity": 102},
            ]
            aud_bpm = 112.0
        elif any(w in mref or w in nm_l for w in ("bass", "sub", "808", "surdo", "membrane", "timpani")):
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.9, "pitch": 48, "velocity": 108},
                {"start_beat": 1.0, "dur_beats": 0.9, "pitch": 43, "velocity": 102},
                {"start_beat": 2.0, "dur_beats": 0.9, "pitch": 46, "velocity": 106},
                {"start_beat": 3.0, "dur_beats": 1.0, "pitch": 48, "velocity": 112},
            ]
            aud_bpm = 108.0
        else:
            motif = [
                {"start_beat": 0.0, "dur_beats": 0.85, "pitch": 60, "velocity": 96},
                {"start_beat": 0.75, "dur_beats": 0.85, "pitch": 63, "velocity": 100},
                {"start_beat": 1.5, "dur_beats": 0.85, "pitch": 67, "velocity": 104},
                {"start_beat": 2.25, "dur_beats": 1.6, "pitch": 70, "velocity": 106},
                {"start_beat": 2.25, "dur_beats": 1.6, "pitch": 60, "velocity": 86},
                {"start_beat": 2.25, "dur_beats": 1.6, "pitch": 63, "velocity": 86},
            ]
            aud_bpm = 112.0
        pcm, v_lbl = _render_notes_preview_pcm(
            motif,
            length_bars=1.0,
            bpm=aud_bpm,
            bpb=4.0,
            key_s=key_s,
            sample_rate=sample_rate,
            max_sec=min(5.0, max_sec),
            voice=node,
            src_dir=src_dir,
            wasm_engine=wasm_engine,
        )
        dur = len(pcm) / float(sample_rate)
        return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · {v_lbl} ({dur:.1f}s)"}

    mods = [dict(m) for m in (node.payload.get("modules") or ()) if isinstance(m, dict)]
    fx_motif = [
        {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 48, "velocity": 92},
        {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 60, "velocity": 96},
        {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 63, "velocity": 94},
        {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 67, "velocity": 96},
        {"start_beat": 0.0, "dur_beats": 1.5, "pitch": 70, "velocity": 92},
        {"start_beat": 2.0, "dur_beats": 1.6, "pitch": 53, "velocity": 92},
        {"start_beat": 2.0, "dur_beats": 1.6, "pitch": 60, "velocity": 94},
        {"start_beat": 2.0, "dur_beats": 1.6, "pitch": 65, "velocity": 96},
        {"start_beat": 2.0, "dur_beats": 1.6, "pitch": 68, "velocity": 94},
        {"start_beat": 2.0, "dur_beats": 1.6, "pitch": 72, "velocity": 92},
    ]
    dry, _ = _render_notes_preview_pcm(
        fx_motif,
        length_bars=1.0,
        bpm=108.0,
        bpb=4.0,
        key_s=key_s,
        sample_rate=sample_rate,
        max_sec=min(4.0, max_sec),
        wasm_engine=wasm_engine,
        fallback_cart_id="gestate_epiano_v1",
    )
    wet, _tail = process_fx_chain(dry, sample_rate, mods, extend_tail=True)
    pcm = _trim_fade_and_limit(wet, sample_rate, min(7.0, max_sec))
    dur = len(pcm) / float(sample_rate)
    return {"audio": pcm, "sample_rate": int(sample_rate), "duration_sec": dur, "label": f"{disp} · FX preview ({dur:.1f}s)"}
