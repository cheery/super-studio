"""Project Library Discovery, Recent History, Safe Path Validation & Multi-Format Export (`SPEC-044` / `WRK-051`).

Provides:
  - `default_projects_root()` / `recent_projects_file()` (env-overrideable for tests)
  - `list_projects()` & `record_recent_project()`
  - `resolve_new_project_dir()` & `resolve_open_project_dir()` (fail-closed slug/path validation)
  - `export_project_outputs()` supporting `wav`, `mp3` (320 kbps via ffmpeg), `stems` (sample-aligned
    per-channel WAVs with Mixer FX & automation), and `zip` (self-contained portable bundle).
"""
from __future__ import annotations

import datetime as _dt
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Mapping

import numpy as np

from core import ProvenanceGraph
from core.export_targets import (
    BATCH_EXPORT_MODES,
    board_muted_channel_ids,
    discover_project_export_variants,
    resolve_default_export_stem,
)
from .audio_io import write_audio_file
from .bundle import bundle_project
from .mixer_dsp import FX_ROLE_PRESETS, apply_gain_and_pan, evaluate_automation_samples
from .runner import StudioRunner

EXPORT_MODES: tuple[str, ...] = ("wav", "mp3", "stems", "zip")

_FINNISH_TRANS = str.maketrans({
    "ä": "a", "ö": "o", "å": "a",
    "Ä": "a", "Ö": "o", "Å": "a",
})
_SLUG_RE = re.compile(r"[^a-z0-9_\-]+")
_MAX_RECENT = 24


def default_projects_root() -> Path:
    env = os.environ.get("SUPER_STUDIO_PROJECTS_DIR", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / "super-studio-projects").resolve()


def recent_projects_file() -> Path:
    env = os.environ.get("SUPER_STUDIO_RECENT_FILE", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".config" / "super-studio" / "recent_projects.json").resolve()


def ui_prefs_file() -> Path:
    env = os.environ.get("SUPER_STUDIO_UI_PREFS_FILE", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".config" / "super-studio" / "ui_prefs.json").resolve()


def load_ui_prefs(prefs_file: Path | str | None = None) -> dict[str, Any]:
    """Fail-safe loader for persisted Gesso UI preferences (`~/.config/super-studio/ui_prefs.json`)."""
    if (
        prefs_file is None
        and not os.environ.get("SUPER_STUDIO_UI_PREFS_FILE", "").strip()
        and os.environ.get("PYTEST_CURRENT_TEST")
    ):
        return {}
    pf = Path(prefs_file).expanduser() if prefs_file is not None else ui_prefs_file()
    if not pf.is_file():
        return {}
    try:
        data = json.loads(pf.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return dict(data)
    except Exception:
        pass
    return {}


def save_ui_prefs(updates: dict[str, Any], *, prefs_file: Path | str | None = None) -> dict[str, Any]:
    """Atomically merge and persist Gesso UI preferences."""
    if (
        prefs_file is None
        and not os.environ.get("SUPER_STUDIO_UI_PREFS_FILE", "").strip()
        and os.environ.get("PYTEST_CURRENT_TEST")
    ):
        return dict(updates)
    pf = Path(prefs_file).expanduser() if prefs_file is not None else ui_prefs_file()
    cur = load_ui_prefs(pf)
    cur.update(updates)
    try:
        pf.parent.mkdir(parents=True, exist_ok=True)
        tmp = pf.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(pf)
    except OSError:
        pass
    return cur


def slugify_project_name(raw: str) -> str:
    s = str(raw or "").strip().translate(_FINNISH_TRANS).lower()
    s = _SLUG_RE.sub("_", s).strip("._-")
    return s


def load_recent_projects(recent_file: Path | str | None = None) -> list[str]:
    rf = Path(recent_file).expanduser() if recent_file is not None else recent_projects_file()
    if not rf.is_file():
        return []
    try:
        data = json.loads(rf.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [str(x) for x in data if isinstance(x, str) and x.strip()]
    except Exception:
        pass
    return []


def record_recent_project(
    project_dir: Path | str,
    *,
    recent_file: Path | str | None = None,
) -> list[str]:
    rf = Path(recent_file).expanduser() if recent_file is not None else recent_projects_file()
    target = str(Path(project_dir).expanduser().resolve())
    items = [p for p in load_recent_projects(rf) if p != target]
    items.insert(0, target)
    items = items[:_MAX_RECENT]
    try:
        rf.parent.mkdir(parents=True, exist_ok=True)
        rf.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass
    return items


def replace_recent_project(
    old_dir: Path | str,
    new_dir: Path | str,
    *,
    recent_file: Path | str | None = None,
) -> list[str]:
    """Replace `old_dir` with `new_dir` in `recent_projects.json` (promoted to top, deduplicated)."""
    rf = Path(recent_file).expanduser() if recent_file is not None else recent_projects_file()
    old_s = str(Path(old_dir).expanduser().resolve())
    new_s = str(Path(new_dir).expanduser().resolve())
    items = [p for p in load_recent_projects(rf) if p not in (old_s, new_s)]
    items.insert(0, new_s)
    items = items[:_MAX_RECENT]
    try:
        rf.parent.mkdir(parents=True, exist_ok=True)
        rf.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass
    return items


def next_sketch_project_name(
    projects_root: Path | str | None = None,
    *,
    prefix: str = "luonnos",
    today: _dt.date | None = None,
) -> tuple[str, str]:
    """Return `(dir_slug, display_title)` for the next free dated Quick Sketch project (`SPEC-058`)."""
    root = Path(projects_root).expanduser().resolve() if projects_root is not None else default_projects_root()
    pfx = slugify_project_name(prefix) or "luonnos"
    d = today or _dt.date.today()
    date_s = d.strftime("%Y-%m-%d")
    label_pfx = pfx.replace("_", " ").title()
    for idx in range(1, 1000):
        slug = f"{pfx}_{date_s}_{idx:02d}"
        if not (root / slug).exists():
            return slug, f"{label_pfx} {date_s} #{idx}"
    raise RuntimeError(f"Could not allocate a free sketch folder under {root}")


def resolve_rename_project_dir(
    current_dir: Path | str,
    new_name: str,
) -> tuple[Path, str]:
    """Validate and resolve target sibling directory for `project.rename` (fail-closed, `SPEC-058`)."""
    raw = str(new_name or "").strip()
    if not raw:
        raise ValueError("New project name cannot be empty")
    if "/" in raw or "\\" in raw or raw in (".", "..") or ".." in raw:
        raise ValueError(f"Invalid project name `{raw}` (use a plain song/folder name without path separators)")
    slug = slugify_project_name(raw)
    if not slug:
        raise ValueError(f"Project name `{raw}` contains no valid filename characters")
    cur = Path(current_dir).expanduser().resolve()
    target = (cur.parent / slug).resolve()
    if target.parent != cur.parent:
        raise ValueError(f"Invalid target folder `{target}`")
    if target != cur and target.exists():
        raise FileExistsError(f"A folder named `{slug}` already exists in `{cur.parent}`")
    return target, raw


def _inspect_project_dir(pdir: Path, *, current_resolved: Path | None, recent_rank: int | None) -> dict[str, Any] | None:
    gpath = pdir / "studio.json"
    if not gpath.is_file():
        return None
    title = ""
    album = ""
    bpm = "120"
    key = ""
    is_seed = False
    node_count = 0
    clip_count = 0
    try:
        raw = json.loads(gpath.read_text(encoding="utf-8"))
        nodes_list = raw.get("nodes") or []
        tags = raw.get("tags") or {}
        by_id = {str(n.get("id")): n for n in nodes_list if isinstance(n, dict) and n.get("id")}
        node_count = len(by_id)

        def _tag_val(tag_name: str) -> str:
            nid = tags.get(tag_name)
            n = by_id.get(str(nid)) if nid else None
            if not n:
                return ""
            pl = n.get("payload") or {}
            return str(pl.get("value") or "").strip()

        title = _tag_val("project.title")
        album = _tag_val("project.album")
        bpm = _tag_val("project.bpm") or bpm
        key = _tag_val("project.key")
        is_seed = _tag_val("project.seed").lower() in ("1", "true", "yes", "seed")
        for n in nodes_list:
            if isinstance(n, dict) and n.get("kind") == "track":
                clips = (n.get("payload") or {}).get("clips") or []
                clip_count += len(clips)
    except Exception:
        pass

    try:
        mtime = float(gpath.stat().st_mtime)
    except OSError:
        mtime = 0.0

    resolved = pdir.resolve()
    return {
        "path": str(resolved),
        "dir_name": resolved.name,
        "title": title,
        "album": album,
        "display_name": title or resolved.name,
        "bpm": bpm,
        "key": key,
        "is_seed": is_seed,
        "node_count": node_count,
        "clip_count": clip_count,
        "mtime": mtime,
        "is_current": (current_resolved is not None and resolved == current_resolved),
        "is_recent": recent_rank is not None,
        "_recent_rank": recent_rank if recent_rank is not None else 10**6,
    }


def list_projects(
    projects_root: Path | str | None = None,
    *,
    current_dir: Path | str | None = None,
    recent_file: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Discover Super Studio projects from `projects_root`, recent list, and `current_dir`."""
    root = Path(projects_root).expanduser().resolve() if projects_root is not None else default_projects_root()
    cur_res = Path(current_dir).expanduser().resolve() if current_dir is not None else None
    recents = load_recent_projects(recent_file)
    recent_rank = {str(Path(p).expanduser().resolve()): idx for idx, p in enumerate(recents)}

    candidates: dict[str, Path] = {}
    if cur_res is not None and (cur_res / "studio.json").is_file():
        candidates[str(cur_res)] = cur_res
    for rp in recents:
        p = Path(rp).expanduser()
        if p.is_dir() and (p / "studio.json").is_file():
            pr = p.resolve()
            candidates[str(pr)] = pr
    if root.is_dir():
        try:
            for child in root.iterdir():
                if child.is_dir() and (child / "studio.json").is_file():
                    cr = child.resolve()
                    candidates[str(cr)] = cr
        except OSError:
            pass

    items: list[dict[str, Any]] = []
    for key_str, pdir in candidates.items():
        info = _inspect_project_dir(pdir, current_resolved=cur_res, recent_rank=recent_rank.get(key_str))
        if info is not None:
            items.append(info)

    items.sort(
        key=lambda it: (
            0 if it["is_current"] else 1,
            it["_recent_rank"],
            -float(it["mtime"]),
            it["dir_name"].lower(),
        )
    )
    for it in items:
        it.pop("_recent_rank", None)
    return items


def resolve_new_project_dir(
    name_or_path: str,
    *,
    projects_root: Path | str | None = None,
) -> tuple[Path, str]:
    """Validate and resolve target directory for `project.new`. Returns `(target_dir, inferred_title)`."""
    raw = str(name_or_path or "").strip()
    if not raw:
        raise ValueError("Project name or path cannot be empty")
    root = Path(projects_root).expanduser().resolve() if projects_root is not None else default_projects_root()

    looks_like_path = ("/" in raw) or raw.startswith("~") or (os.sep in raw)
    if looks_like_path:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            # Reject relative path traversal (e.g. `../escape`)
            parts = p.parts
            if ".." in parts or "." in parts:
                raise ValueError(f"Invalid relative project path `{raw}` (path traversal is not allowed)")
            p = (root / p).resolve()
            try:
                p.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"Relative project path `{raw}` escapes projects root") from exc
        else:
            p = p.resolve()
        inferred_title = p.name.replace("_", " ").replace("-", " ").strip().title()
    else:
        if raw in (".", "..") or ".." in raw:
            raise ValueError(f"Invalid project name `{raw}`")
        slug = slugify_project_name(raw)
        if not slug:
            raise ValueError(f"Project name `{raw}` contains no valid filename characters")
        p = (root / slug).resolve()
        inferred_title = raw

    if (p / "studio.json").exists():
        raise FileExistsError(f"Project already exists at `{p}`")
    return p, inferred_title


def resolve_open_project_dir(
    path_or_name: str,
    *,
    projects_root: Path | str | None = None,
) -> Path:
    """Resolve an existing Super Studio project folder (by path, dir name, or slug)."""
    raw = str(path_or_name or "").strip()
    if not raw:
        raise ValueError("Project path or name cannot be empty")
    root = Path(projects_root).expanduser().resolve() if projects_root is not None else default_projects_root()

    direct = Path(raw).expanduser()
    if direct.is_dir() and (direct / "studio.json").is_file():
        return direct.resolve()
    if direct.is_file() and direct.name == "studio.json":
        return direct.parent.resolve()

    if "/" not in raw and not raw.startswith("~") and ".." not in raw:
        cand = root / raw
        if cand.is_dir() and (cand / "studio.json").is_file():
            return cand.resolve()
        slug = slugify_project_name(raw)
        if slug:
            cand2 = root / slug
            if cand2.is_dir() and (cand2 / "studio.json").is_file():
                return cand2.resolve()

    raise FileNotFoundError(f"Super Studio project not found: `{raw}` (expected folder with `studio.json`)")


def _audio_metrics(pcm: np.ndarray, sr: int) -> tuple[float, float, float]:
    dur_sec = round(float(len(pcm)) / float(max(1, sr)), 3)
    peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
    rms = float(np.sqrt(np.mean(np.square(pcm, dtype=np.float64)))) if pcm.size else 0.0
    peak_dbfs = round(20.0 * math.log10(max(peak, 1e-9)), 2)
    rms_db = round(20.0 * math.log10(max(rms, 1e-9)), 2)
    return dur_sec, peak_dbfs, rms_db


def _resolve_active_track_and_mixer(
    graph: ProvenanceGraph,
    *,
    track_id: str | None = None,
    mixer_id: str | None = None,
) -> tuple[str | None, str | None]:
    tid = track_id
    mid = mixer_id
    if mid is None:
        m_tag = graph.get_tag_node("project.master")
        if m_tag is not None and m_tag.kind == "mix_board":
            mid = m_tag.id
        else:
            boards = graph.nodes(kind="mix_board")
            mid = boards[0].id if boards else None
    if tid is None:
        tracks = graph.nodes(kind="track")
        tid = next((t.id for t in tracks if t.payload.get("clips")), tracks[0].id if tracks else None)
    return tid, mid


def _render_master_pcm(
    runner: StudioRunner,
    graph: ProvenanceGraph,
    *,
    track_id: str | None = None,
    mixer_id: str | None = None,
    sample_rate: int = 48000,
) -> tuple[np.ndarray, int, str]:
    tid, mid = _resolve_active_track_and_mixer(graph, track_id=track_id, mixer_id=mixer_id)
    src_node = None
    if tid and tid in graph and graph.get(tid).payload.get("clips"):
        res = runner.render_track_against_mixer(graph, tid, mixer_id=mid, sample_rate=sample_rate)
        src_node = res.node
    elif mid and mid in graph:
        try:
            res = runner.bounce_mix_board(graph, mid, sample_rate=sample_rate)
            src_node = res.node
        except Exception:
            src_node = None
    if src_node is None:
        reals = [n for n in graph.nodes(kind="realization") if not n.payload.get("pending") and n.payload.get("audio_sha256")]
        if not reals:
            raise ValueError("Nothing to export yet — add clips to a Track or render a Take first.")
        src_node = reals[-1]

    sha = str(src_node.payload.get("audio_sha256") or "")
    if not sha or not runner.blob_store.has(sha):
        raise FileNotFoundError(f"Audio blob missing for `{src_node.id}`")
    pcm, sr = runner.blob_store.get_audio(sha, target_sr=sample_rate)
    return pcm, sr, src_node.id


def _render_track_stems(
    runner: StudioRunner,
    graph: ProvenanceGraph,
    *,
    track_id: str | None = None,
    mixer_id: str | None = None,
    sample_rate: int = 48000,
) -> list[tuple[str, np.ndarray, float]]:
    """Render sample-aligned per-channel stereo stems with Mixer channel FX & automation curves."""
    tid, mid = _resolve_active_track_and_mixer(graph, track_id=track_id, mixer_id=mixer_id)
    if not tid or tid not in graph:
        raise ValueError("No Track found for stems export.")
    clip_events, auto_events = runner.flatten_track(graph, tid)
    if not clip_events:
        raise ValueError(f"Track `{tid}` has no active clips to export as stems.")

    bpm, _key, _ = runner._resolve_bpm_and_key(graph, bpm_node_id=None, key_node_id=None, song_map_id=None)

    by_ch: dict[str, list[dict[str, Any]]] = {}
    for ev in clip_events:
        by_ch.setdefault(ev["channel"], []).append(ev)

    routed_buffers: dict[str, tuple[np.ndarray, float, float]] = {}
    for ch_key, evs in by_ch.items():
        routed_buffers[ch_key] = runner._sum_clip_events(graph, evs, bpm=bpm, sample_rate=sample_rate)

    auto_by_target: dict[tuple[str, str], list[tuple[float, float, list[dict[str, Any]]]]] = {}
    for a in auto_events:
        auto_by_target.setdefault((a["channel"], a["param"]), []).append(
            (a["start_beat"], a["duration_beats"], a["points"])
        )

    raw_stems: list[tuple[str, np.ndarray, float]] = []
    consumed_keys: set[str] = set()
    send_inbox: dict[str, list[tuple[np.ndarray, float, float]]] = {}

    if mid and mid in graph:
        board = graph.get(mid)
        ch_ids = list(board.payload.get("channel_ids") or ())
        board_muted = board_muted_channel_ids(board)
        ch_nodes = [graph.get(cid) for cid in ch_ids if cid in graph and graph.get(cid).kind == "mix_channel"]
        any_solo = any(bool(cn.payload.get("solo", False)) for cn in ch_nodes)

        # Render routed instrument/vocal channels first (populating send_inbox for return buses like Room)
        return_channels = []
        for cn in ch_nodes:
            ck = runner._norm_ch_key(str(cn.payload.get("channel_key") or cn.payload.get("name", "")))
            has_direct = bool(cn.payload.get("source_node_id") or cn.payload.get("placements"))
            if ck not in routed_buffers and not has_direct:
                return_channels.append(cn)
                continue
            if bool(cn.payload.get("mute", False)) or (cn.id in board_muted) or (any_solo and not bool(cn.payload.get("solo", False))):
                consumed_keys.add(ck)
                continue
            buf, lead, _tail = runner._synthesize_mix_node(
                graph,
                cn.id,
                bpm=bpm,
                sample_rate=sample_rate,
                send_inbox=send_inbox,
                visiting=set(),
                routed_buffers=routed_buffers,
                auto_by_target=auto_by_target,
                consumed_keys=consumed_keys,
            )
            stem_name = slugify_project_name(str(cn.payload.get("name") or ck)) or ck
            raw_stems.append((stem_name, buf, lead))

        # Render non-empty return/send buses (e.g. Studio Room FX) as their own stem!
        for rn in return_channels:
            if rn.id not in send_inbox:
                continue
            if bool(rn.payload.get("mute", False)) or (rn.id in board_muted) or (any_solo and not bool(rn.payload.get("solo", False))):
                continue
            buf, lead, _tail = runner._synthesize_mix_node(
                graph,
                rn.id,
                bpm=bpm,
                sample_rate=sample_rate,
                send_inbox=send_inbox,
                visiting=set(),
                routed_buffers=routed_buffers,
                auto_by_target=auto_by_target,
            )
            ck = runner._norm_ch_key(str(rn.payload.get("channel_key") or rn.payload.get("name", "")))
            stem_name = slugify_project_name(str(rn.payload.get("name") or ck)) or ck
            raw_stems.append((stem_name, buf, lead))

    # Any routed channels not mapped to a Mixer strip still export cleanly with their automation curves!
    for ck in sorted(k for k in routed_buffers if k not in consumed_keys):
        u_buf, u_lead, _u_tail = routed_buffers[ck]
        g_segs = auto_by_target.get((ck, "gain_db"), [])
        p_segs = auto_by_target.get((ck, "pan"), [])
        g = (
            evaluate_automation_samples(g_segs, num_samples=len(u_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=u_lead, default_value=0.0)
            if g_segs
            else 0.0
        )
        pn = (
            evaluate_automation_samples(p_segs, num_samples=len(u_buf), sample_rate=sample_rate, bpm=bpm, lead_in_sec=u_lead, default_value=0.0)
            if p_segs
            else 0.0
        )
        raw_stems.append((slugify_project_name(ck) or ck, apply_gain_and_pan(u_buf, g, pn), u_lead))

    if not raw_stems:
        raise ValueError("All channels are muted — nothing to export as stems.")

    # Align all stems to a shared downbeat & identical length so they drop straight into any DAW!
    max_lead = max(lead for _nm, _arr, lead in raw_stems)
    max_post = max(max(0.0, float(len(arr)) / float(sample_rate) - lead) for _nm, arr, lead in raw_stems)
    total_n = max(1, int(round((max_lead + max_post) * sample_rate)))

    aligned: list[tuple[str, np.ndarray, float]] = []
    for name, arr, lead in raw_stems:
        out = np.zeros((total_n, 2), dtype=np.float32)
        off = max(0, int(round((max_lead - lead) * sample_rate)))
        end = min(total_n, off + len(arr))
        if end > off:
            out[off:end] = arr[: end - off]
        aligned.append((name, out, max_lead))
    return aligned


def export_project_outputs(
    project_dir: Path | str,
    graph: ProvenanceGraph,
    runner: StudioRunner,
    *,
    mode: str = "wav",
    track_id: str | None = None,
    mixer_id: str | None = None,
    out_path: str | Path | None = None,
    custom_name: str | None = None,
    sample_rate: int = 48000,
) -> dict[str, Any]:
    """Unified 4-mode exporter (`wav`, `mp3`, `stems`, `zip`) with multi-version naming (`SPEC-044` + `SPEC-076`)."""
    norm_mode = str(mode or "wav").strip().lower()
    if norm_mode not in EXPORT_MODES:
        raise ValueError(f"Unsupported export mode `{mode}` (expected one of: {', '.join(EXPORT_MODES)})")

    pdir = Path(project_dir).expanduser().resolve()
    title_node = graph.get_tag_node("project.title")
    raw_stem = (title_node.as_text().strip() if (title_node is not None and title_node.kind == "text") else "") or pdir.name
    proj_stem = slugify_project_name(raw_stem) or pdir.name or "super_studio"
    out_stem = resolve_default_export_stem(
        graph,
        proj_stem,
        track_id=track_id,
        mixer_id=mixer_id,
        custom_name=custom_name,
    )
    exports_dir = pdir / "exports"

    if norm_mode == "zip":
        zp = Path(out_path).expanduser().resolve() if out_path else (exports_dir / f"{proj_stem}_bundle.zip")
        zp.parent.mkdir(parents=True, exist_ok=True)
        res = bundle_project(pdir, graph, export_zip=True, zip_path=zp)
        d = res.to_dict()
        return {
            "mode": "zip",
            "path": str(res.zip_path or zp),
            "assets_copied": d["assets_copied"],
            "paths_relativized": d["paths_relativized"],
            "wasm_bundled": d["wasm_bundled"],
            "wasm_fx_bundled": d["wasm_fx_bundled"],
            "warnings": d["warnings"],
        }

    if norm_mode == "stems":
        stems_stem = out_stem[:-7] if out_stem.endswith("_master") else out_stem
        stems_dir = Path(out_path).expanduser().resolve() if out_path else (exports_dir / f"{stems_stem}_stems")
        stems_dir.mkdir(parents=True, exist_ok=True)
        aligned = _render_track_stems(runner, graph, track_id=track_id, mixer_id=mixer_id, sample_rate=sample_rate)
        written: list[str] = []
        used_names: dict[str, int] = {}
        dur_sec = 0.0
        for idx, (ch_name, pcm, _lead) in enumerate(aligned, start=1):
            cnt = used_names.get(ch_name, 0) + 1
            used_names[ch_name] = cnt
            suffix = f"_{cnt}" if cnt > 1 else ""
            fp = stems_dir / f"{idx:02d}_{ch_name}{suffix}.wav"
            write_audio_file(fp, pcm, sample_rate)
            written.append(str(fp.resolve()))
            dur_sec = max(dur_sec, round(float(len(pcm)) / float(sample_rate), 3))
        return {
            "mode": "stems",
            "path": str(stems_dir.resolve()),
            "stem_files": written,
            "count": len(written),
            "duration_sec": dur_sec,
            "sample_rate": sample_rate,
        }

    # `wav` or `mp3` — render master PCM first
    pcm, sr, src_id = _render_master_pcm(runner, graph, track_id=track_id, mixer_id=mixer_id, sample_rate=sample_rate)
    dur_sec, peak_dbfs, rms_db = _audio_metrics(pcm, sr)

    if norm_mode == "wav":
        wp = Path(out_path).expanduser().resolve() if out_path else (exports_dir / f"{out_stem}.wav")
        wp.parent.mkdir(parents=True, exist_ok=True)
        write_audio_file(wp, pcm, sr)
        return {
            "mode": "wav",
            "path": str(wp.resolve()),
            "duration_sec": dur_sec,
            "peak_dbfs": peak_dbfs,
            "rms_db": rms_db,
            "source_node_id": src_id,
            "sample_rate": sr,
        }

    # `mp3` (320 kbps stereo via ffmpeg)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("`ffmpeg` is required for MP3 export (not found on PATH); export WAV instead or install ffmpeg.")
    mp = Path(out_path).expanduser().resolve() if out_path else (exports_dir / f"{out_stem}.mp3")
    mp.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ss_mp3_") as td:
        tmp_wav = Path(td) / "master.wav"
        write_audio_file(tmp_wav, pcm, sr)
        proc = subprocess.run(
            [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_wav), "-codec:a", "libmp3lame", "-b:a", "320k", str(mp)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0 or not mp.is_file():
            err_msg = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            raise RuntimeError(f"ffmpeg MP3 export failed: {err_msg}")
    return {
        "mode": "mp3",
        "path": str(mp.resolve()),
        "bitrate_kbps": 320,
        "duration_sec": dur_sec,
        "peak_dbfs": peak_dbfs,
        "rms_db": rms_db,
        "source_node_id": src_id,
        "sample_rate": sr,
    }


def export_project_all_variants(
    project_dir: Path | str,
    graph: ProvenanceGraph,
    runner: StudioRunner,
    *,
    mode: str = "wav",
    out_dir: str | Path | None = None,
    sample_rate: int = 48000,
) -> dict[str, Any]:
    """Batch-export every pinned or auto-discovered project variant into `exports/` (`SPEC-076`)."""
    norm_mode = str(mode or "wav").strip().lower()
    if norm_mode not in BATCH_EXPORT_MODES:
        raise ValueError(
            f"Unsupported batch export mode `{mode}` (expected one of: {', '.join(BATCH_EXPORT_MODES)})"
        )
    pdir = Path(project_dir).expanduser().resolve()
    title_node = graph.get_tag_node("project.title")
    raw_stem = (title_node.as_text().strip() if (title_node is not None and title_node.kind == "text") else "") or pdir.name
    proj_stem = slugify_project_name(raw_stem) or pdir.name or "super_studio"

    variants = discover_project_export_variants(graph, proj_stem, default_mode=norm_mode)
    if not variants:
        raise ValueError("No exportable track or mixer variants found in this project")

    target_dir = Path(out_dir).expanduser().resolve() if out_dir else (pdir / "exports")
    target_dir.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    files: list[str] = []
    for var in variants:
        eff_mode = norm_mode
        if eff_mode == "stems":
            stems_stem = var.stem[:-7] if var.stem.endswith("_master") else var.stem
            dst = target_dir / f"{stems_stem}_stems"
        else:
            dst = target_dir / f"{var.stem}.{eff_mode}"
        res = export_project_outputs(
            pdir,
            graph,
            runner,
            mode=eff_mode,
            track_id=var.track_id,
            mixer_id=var.mixer_id,
            out_path=dst,
            sample_rate=sample_rate,
        )
        items.append({
            "target_id": var.target_id,
            "label": var.label,
            "track_id": var.track_id,
            "mixer_id": var.mixer_id,
            "stem": var.stem,
            "pinned": var.pinned,
            **res,
        })
        files.append(str(res["path"]))

    return {
        "mode": norm_mode,
        "dir": str(target_dir),
        "count": len(items),
        "files": files,
        "items": items,
    }


def build_clean_starter_graph() -> ProvenanceGraph:
    """Build a clean minimal starter project (`WRK-092`): zero phrases/voices, one `Main Arrangement` (Automation lane), `Master Mix` + `Master Bus FX` + `Studio Room (Send)`."""
    g = ProvenanceGraph()
    bpm = g.create_node("decimal", {"value": Decimal("120"), "unit": "BPM"}, node_id="bpm", name="Tempo (BPM)", label="Tempo (BPM)")
    key = g.create_node("text", {"value": "C major", "language": "en", "role": "key"}, node_id="key", name="Song Key", label="Song Key")
    g.bind_tag("project.bpm", bpm.id)
    g.bind_tag("project.key", key.id)

    g.create_node(
        "track",
        {
            "name": "Main Arrangement",
            "length_bars": 8,
            "lanes": [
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

    m_gain = g.create_node("decimal", {"value": Decimal("0"), "unit": "dB"}, name="")
    m_lufs = g.create_node("decimal", {"value": Decimal("-14"), "unit": "LUFS"}, name="")
    m_fx = g.create_node(
        "fx_chain",
        {"modules": FX_ROLE_PRESETS["master"], "preset": "master"},
        name="Master Bus FX",
        label="Master Bus FX",
    )
    master = g.create_node(
        "mix_board",
        {
            "name": "Master Mix",
            "channel_ids": [ch_room.id],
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
    g._undo_stack.clear()
    g._redo_stack.clear()
    return g
