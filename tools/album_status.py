#!/usr/bin/env python3
"""Daily album & uncollected-song inventory tool for Super Studio.

Scans `~/super-studio-projects/` and `<repo>/albums/` using pure stdlib JSON
(< 100 ms) to report which finished/active songs are NOT yet on any album,
along with their BPM, time signature, key, bar count, estimated duration, and combined runtime.

Usage:
    python3 tools/album_status.py
    python3 tools/album_status.py --all
    python3 tools/album_status.py --json
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import re
from typing import Any

_FINNISH_TRANS = str.maketrans({
    "ä": "a", "ö": "o", "å": "a",
    "Ä": "a", "Ö": "o", "Å": "a",
})
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_LEAD_NUM_RE = re.compile(r"^\d+[\s._-]+")


def _norm_slug(raw: str) -> str:
    s = str(raw or "").strip().translate(_FINNISH_TRANS).lower()
    s = _LEAD_NUM_RE.sub("", s)
    return _NON_ALNUM_RE.sub("_", s).strip("_")


def _fmt_mmss(sec: float) -> str:
    total = max(0, int(round(float(sec))))
    return f"{total // 60}:{total % 60:02d}"


def _beats_per_bar(ts: str) -> float:
    s = str(ts or "4/4").strip()
    if "/" in s:
        try:
            num, den = s.split("/", 1)
            return max(1.0, float(num) * 4.0 / float(den))
        except Exception:
            pass
    return 4.0


def _extract_track_meters(tp: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    """Return `(primary_time_sig, ordered_unique_meters)` from a Track payload."""
    base_ts = str(tp.get("time_sig") or "4/4").strip() or "4/4"
    ordered: list[str] = [base_ts]
    raw_mcs = tp.get("meter_changes")
    if isinstance(raw_mcs, list):
        parsed_mcs: list[tuple[int, str]] = []
        for item in raw_mcs:
            if not isinstance(item, dict):
                continue
            ts = str(item.get("time_sig") or "").strip()
            if not ts or "/" not in ts:
                continue
            try:
                bar_no = int(item.get("bar") or 1)
            except Exception:
                bar_no = 1
            parsed_mcs.append((bar_no, ts))
        parsed_mcs.sort(key=lambda x: x[0])
        for bar_no, ts in parsed_mcs:
            if bar_no <= 1 and len(ordered) == 1:
                ordered[0] = ts
            elif ts not in ordered:
                ordered.append(ts)
    return ordered[0], tuple(ordered)


def _fmt_meter(time_sig: str, meters: tuple[str, ...] | list[str]) -> str:
    seq = list(meters or ()) or [str(time_sig or "4/4")]
    if len(seq) == 1:
        return seq[0]
    if len(seq) == 2:
        joined = f"{seq[0]}→{seq[1]}"
        if len(joined) <= 8:
            return joined
    return f"{seq[0]}+"


@dataclass(frozen=True)
class AlbumSummary:
    dir_name: str
    title: str
    track_count: int
    duration_sec: float
    status: str
    is_sketch: bool
    track_keys: tuple[str, ...]


@dataclass(frozen=True)
class ProjectStatus:
    dir_name: str
    title: str
    bpm: float
    time_sig: str
    meters: tuple[str, ...]
    key: str
    bars: int
    clip_count: int
    phrase_count: int
    est_duration_sec: float
    modified_date: str
    category: str  # "uncollected" | "in_album" | "album_container" | "sketch_empty"
    albums: tuple[str, ...]
    album_tag: str = ""
    notes: str = ""


def _split_album_tag(raw: str) -> list[str]:
    """Split a `#project.album` string into ordered unique non-empty album titles."""
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;\n]+", str(raw or "")):
        item = part.strip()
        if not item:
            continue
        k = item.casefold()
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _merge_album_names(existing: str, additions: list[str], *, overwrite: bool = False) -> str:
    """Merge manifest album titles into an existing `#project.album` value without losing manual entries."""
    base = [] if overwrite else _split_album_tag(existing)
    seen = {x.casefold() for x in base}
    for name in additions:
        item = str(name or "").strip()
        if item and item.casefold() not in seen:
            seen.add(item.casefold())
            base.append(item)
    return ", ".join(base)


def _extract_project_from_source_wav(raw_path: str) -> str:
    s = str(raw_path or "").strip()
    if not s:
        return ""
    parts = Path(s).parts
    for i, part in enumerate(parts):
        if part == "super-studio-projects" and i + 1 < len(parts):
            return _norm_slug(parts[i + 1])
    return ""


def scan_albums(albums_dir: Path, *, include_sketches: bool = False) -> list[AlbumSummary]:
    """Read all album manifests (`album_manifest.json` / `tracklist_meta.json`) in `albums_dir`."""
    if not albums_dir.is_dir():
        return []
    out: list[AlbumSummary] = []
    for d in sorted(albums_dir.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        is_sketch = "sketsi" in d.name.lower() or "sketch" in d.name.lower()
        if is_sketch and not include_sketches:
            continue
        manifest: dict[str, Any] | None = None
        meta_fallback: dict[str, Any] | None = None
        for fn in ("album_manifest.json", "tracklist_meta.json"):
            p = d / fn
            if p.is_file():
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and isinstance(raw.get("tracks"), list):
                        if manifest is None:
                            manifest = raw
                        else:
                            meta_fallback = raw
                except Exception:
                    pass
        if manifest is None:
            continue
        title = str(manifest.get("album") or manifest.get("title") or d.name).strip()
        status = str(manifest.get("status") or (meta_fallback or {}).get("status") or "").strip()
        dur_sec = float(manifest.get("duration_sec") or (meta_fallback or {}).get("duration_sec") or 0.0)
        need_sum_dur = dur_sec <= 0.0
        keys: set[str] = set()
        tracks = manifest.get("tracks") or []
        for t in tracks:
            if not isinstance(t, dict):
                continue
            for field in ("source_wav", "src", "wav"):
                pk = _extract_project_from_source_wav(str(t.get(field) or ""))
                if pk:
                    keys.add(pk)
            for field in ("project", "source_project", "slug", "title"):
                nk = _norm_slug(str(t.get(field) or ""))
                if nk:
                    keys.add(nk)
            if need_sum_dur and t.get("duration_sec"):
                try:
                    dur_sec += float(t["duration_sec"])
                except Exception:
                    pass
        out.append(
            AlbumSummary(
                dir_name=d.name,
                title=title,
                track_count=len(tracks),
                duration_sec=dur_sec,
                status=status,
                is_sketch=is_sketch,
                track_keys=tuple(sorted(keys)),
            )
        )
    return out


def _inspect_project(proj_dir: Path, album_key_map: dict[str, list[str]]) -> ProjectStatus | None:
    sf = proj_dir / "studio.json"
    if not sf.is_file():
        return None
    try:
        raw = json.loads(sf.read_text(encoding="utf-8"))
    except Exception:
        return None
    nodes = raw.get("nodes") or {}
    tags = raw.get("tags") or {}
    if isinstance(nodes, list):
        node_map = {str(n.get("id")): n for n in nodes if isinstance(n, dict) and n.get("id")}
    elif isinstance(nodes, dict):
        node_map = nodes
    else:
        node_map = {}

    def _tag_node(tag_name: str) -> dict[str, Any] | None:
        nid = tags.get(tag_name)
        if isinstance(nid, list):
            nid = nid[0] if nid else None
        if isinstance(nid, str) and nid in node_map:
            return node_map[nid]
        return None

    # BPM & Key & Title
    bpm = 120.0
    bpm_n = _tag_node("project.bpm") or node_map.get("bpm")
    if isinstance(bpm_n, dict):
        try:
            bpm = max(30.0, float((bpm_n.get("payload") or {}).get("value", 120.0)))
        except Exception:
            pass
    key_s = ""
    key_n = _tag_node("project.key") or node_map.get("key")
    if isinstance(key_n, dict):
        kp = key_n.get("payload") or {}
        key_s = str(kp.get("text") or kp.get("value") or "").strip()
    title_s = ""
    title_n = _tag_node("project.title")
    if isinstance(title_n, dict):
        tp_n = title_n.get("payload") or {}
        title_s = str(tp_n.get("text") or tp_n.get("value") or "").strip()
    if not title_s:
        title_s = proj_dir.name.replace("_", " ").strip()
    notes_s = ""
    notes_n = _tag_node("project.notes")
    if isinstance(notes_n, dict):
        np_n = notes_n.get("payload") or {}
        notes_s = str(np_n.get("text") or np_n.get("value") or "").strip()
    album_tag_s = ""
    album_n = _tag_node("project.album")
    if isinstance(album_n, dict):
        ap_n = album_n.get("payload") or {}
        album_tag_s = str(ap_n.get("text") or ap_n.get("value") or "").strip()

    # Track stats (prefer `track_song`, else track with most clips)
    tracks = [n for n in node_map.values() if isinstance(n, dict) and n.get("kind") == "track"]
    phrases = [n for n in node_map.values() if isinstance(n, dict) and n.get("kind") == "phrase"]
    active_tr = node_map.get("track_song")
    if not isinstance(active_tr, dict) or active_tr.get("kind") != "track":
        active_tr = max(tracks, key=lambda t: len((t.get("payload") or {}).get("clips") or ()), default=None)
    clip_count = 0
    bars = 0
    est_sec = 0.0
    time_sig = "4/4"
    meters: tuple[str, ...] = ("4/4",)
    if isinstance(active_tr, dict):
        tp = active_tr.get("payload") or {}
        clips = list(tp.get("clips") or ())
        clip_count = len(clips)
        time_sig, meters = _extract_track_meters(tp)
        bpb = _beats_per_bar(time_sig)
        try:
            bars = max(0, int(round(float(tp.get("length_bars") or 0))))
        except Exception:
            bars = 0
        max_beat = float(bars) * bpb
        for cl in clips:
            if not isinstance(cl, dict):
                continue
            try:
                sb = float(cl.get("start_beat") or 0.0)
            except Exception:
                sb = 0.0
            src_id = str(cl.get("source_node_id") or cl.get("realization_id") or "")
            src_n = node_map.get(src_id)
            span_b = bpb
            if isinstance(src_n, dict):
                sp = src_n.get("payload") or {}
                if src_n.get("kind") == "realization":
                    dur_s = float(sp.get("duration_sec") or 0.0)
                    if dur_s > 0:
                        span_b = dur_s * bpm / 60.0
                elif src_n.get("kind") in ("phrase", "track"):
                    try:
                        span_b = max(bpb, float(sp.get("length_bars") or 1) * bpb)
                    except Exception:
                        pass
            max_beat = max(max_beat, sb + span_b)
        if clip_count > 0:
            bars = max(bars, int(math.ceil(max_beat / bpb)))
            est_sec = (max_beat * 60.0) / bpm

    # Match against albums via folder slug, normalized project title, or explicit `#project.album` tag
    cand_keys = {_norm_slug(proj_dir.name)}
    tk = _norm_slug(title_s)
    if tk:
        cand_keys.add(tk)
    matched_albums: list[str] = []
    seen_alb: set[str] = set()
    for ck in sorted(cand_keys):
        for alb_name in album_key_map.get(ck, ()):
            if alb_name.casefold() not in seen_alb:
                seen_alb.add(alb_name.casefold())
                matched_albums.append(alb_name)
    for tag_alb in _split_album_tag(album_tag_s):
        if tag_alb.casefold() not in seen_alb:
            seen_alb.add(tag_alb.casefold())
            matched_albums.append(tag_alb)

    seed_n = _tag_node("project.seed")
    seed_val = ""
    if isinstance(seed_n, dict):
        sp_n = seed_n.get("payload") or {}
        seed_val = str(sp_n.get("value") or sp_n.get("text") or "").strip().lower()
    is_seed = seed_val in ("1", "true", "yes", "seed")

    is_container = proj_dir.name.lower().endswith("_album")
    if matched_albums:
        category = "in_album"
    elif is_container:
        category = "album_container"
    elif is_seed:
        category = "seed_source"
    elif clip_count <= 0:
        category = "sketch_empty"
    else:
        category = "uncollected"

    mtime = datetime.fromtimestamp(sf.stat().st_mtime).strftime("%Y-%m-%d")
    return ProjectStatus(
        dir_name=proj_dir.name,
        title=title_s,
        bpm=round(bpm, 1),
        time_sig=time_sig,
        meters=meters,
        key=key_s or "—",
        bars=bars,
        clip_count=clip_count,
        phrase_count=len(phrases),
        est_duration_sec=round(est_sec, 1),
        modified_date=mtime,
        category=category,
        albums=tuple(matched_albums),
        album_tag=album_tag_s,
        notes=notes_s,
    )


def _write_project_album_tag(studio_file: Path, album_value: str) -> bool:
    """Persist `#project.album` into `studio.json` via canonical `ProvenanceGraph` nodes."""
    import sys

    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from core import ProvenanceGraph

    g = ProvenanceGraph.load_json(studio_file)
    try:
        node = g.resolve_tag("project.album")
    except KeyError:
        node = None
    val = str(album_value).strip()
    if node is not None and node.kind == "text" and node.is_editable:
        if node.as_text().strip() == val:
            return False
        p = node.payload_copy()
        p["value"] = val
        if not p.get("role"):
            p["role"] = "project_album"
        g.update_node(node.id, p)
    else:
        created = g.create_node(
            "text",
            {"value": val, "language": "fi", "role": "project_album"},
            name="Published Album",
            label="Published Album",
        )
        g.bind_tag("project.album", created.id)
    g.save_json(studio_file)
    return True


def sync_album_tags(
    projects_dir: Path,
    albums_dir: Path,
    *,
    include_sketches: bool = False,
    dry_run: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Stamp canonical `#project.album` metadata on every project matched in `albums/` manifests."""
    albums = scan_albums(albums_dir, include_sketches=include_sketches)
    album_key_map: dict[str, list[str]] = {}
    for alb in albums:
        for k in alb.track_keys:
            album_key_map.setdefault(k, [])
            if alb.title not in album_key_map[k]:
                album_key_map[k].append(alb.title)

    updated: list[dict[str, str]] = []
    unchanged: list[str] = []
    unmatched: list[str] = []

    if projects_dir.is_dir():
        for d in sorted(projects_dir.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            sf = d / "studio.json"
            if not sf.is_file():
                continue
            st = _inspect_project(d, album_key_map)
            if st is None:
                continue
            # Only stamp albums backed by album manifests (preserving any extra manual tag entries).
            cand_keys = {_norm_slug(d.name)}
            tk = _norm_slug(st.title)
            if tk:
                cand_keys.add(tk)
            manifest_albums: list[str] = []
            seen_m: set[str] = set()
            for ck in sorted(cand_keys):
                for alb_name in album_key_map.get(ck, ()):
                    if alb_name.casefold() not in seen_m:
                        seen_m.add(alb_name.casefold())
                        manifest_albums.append(alb_name)
            if not manifest_albums:
                unmatched.append(d.name)
                continue
            new_val = _merge_album_names(st.album_tag, manifest_albums, overwrite=overwrite)
            if new_val == st.album_tag.strip():
                unchanged.append(d.name)
                continue
            if not dry_run:
                _write_project_album_tag(sf, new_val)
            updated.append({
                "dir_name": d.name,
                "title": st.title,
                "old_album": st.album_tag,
                "new_album": new_val,
            })

    return {
        "projects_dir": str(projects_dir),
        "albums_dir": str(albums_dir),
        "dry_run": bool(dry_run),
        "updated_count": len(updated),
        "unchanged_count": len(unchanged),
        "unmatched_count": len(unmatched),
        "updated": updated,
        "unchanged": unchanged,
        "unmatched": unmatched,
    }


def build_inventory(
    projects_dir: Path,
    albums_dir: Path,
    *,
    include_sketches: bool = False,
) -> dict[str, Any]:
    albums = scan_albums(albums_dir, include_sketches=include_sketches)
    album_key_map: dict[str, list[str]] = {}
    for alb in albums:
        for k in alb.track_keys:
            album_key_map.setdefault(k, [])
            if alb.title not in album_key_map[k]:
                album_key_map[k].append(alb.title)

    projects: list[ProjectStatus] = []
    if projects_dir.is_dir():
        for d in sorted(projects_dir.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            st = _inspect_project(d, album_key_map)
            if st is not None:
                projects.append(st)

    uncollected = [p for p in projects if p.category == "uncollected"]
    in_album = [p for p in projects if p.category == "in_album"]
    seeds = [p for p in projects if p.category == "seed_source"]
    containers = [p for p in projects if p.category == "album_container"]
    empty = [p for p in projects if p.category == "sketch_empty"]
    uncollected.sort(key=lambda p: (p.modified_date, p.dir_name), reverse=True)

    meter_counts: dict[str, int] = {}
    for p in uncollected:
        m_lbl = _fmt_meter(p.time_sig, p.meters)
        meter_counts[m_lbl] = meter_counts.get(m_lbl, 0) + 1
    meter_counts = dict(sorted(meter_counts.items(), key=lambda kv: (-kv[1], kv[0])))

    return {
        "projects_dir": str(projects_dir),
        "albums_dir": str(albums_dir),
        "counts": {
            "uncollected": len(uncollected),
            "in_album": len(in_album),
            "seed_sources": len(seeds),
            "album_containers": len(containers),
            "sketch_empty": len(empty),
            "total_projects": len(projects),
            "albums": len(albums),
        },
        "meter_counts": meter_counts,
        "uncollected_duration_sec": round(sum(p.est_duration_sec for p in uncollected), 1),
        "uncollected": [asdict(p) for p in uncollected],
        "in_album": [asdict(p) for p in in_album],
        "seed_sources": [asdict(p) for p in seeds],
        "album_containers": [asdict(p) for p in containers],
        "sketch_empty": [asdict(p) for p in empty],
        "albums": [asdict(a) for a in albums],
    }


def format_report(inv: dict[str, Any], *, show_all: bool = False) -> str:
    c = inv["counts"]
    lines: list[str] = []
    tot_dur = _fmt_mmss(inv["uncollected_duration_sec"])
    lines.append(
        f"=== SUPER STUDIO ALBUM STATUS: {c['uncollected']} biisiä ilman albumia "
        f"(~{tot_dur}) | {c['in_album']} albumissa | {c['albums']} albumia ==="
    )
    uncol = inv["uncollected"]
    if uncol:
        lines.append("")
        lines.append("BIISIT ILMAN ALBUMIA (uusin ensin):")
        lines.append(
            f"  {'Kansio':<26} {'Nimi':<26} {'BPM':>5} {'Tahti':<8} {'Key':<10} {'Tahdit':>6} {'Kesto':>6} {'Klipit':>6} {'Muokattu':<10}"
        )
        lines.append("  " + "-" * 111)
        for p in uncol:
            m_str = _fmt_meter(p.get("time_sig", "4/4"), p.get("meters") or ())
            lines.append(
                f"  {p['dir_name'][:26]:<26} {p['title'][:26]:<26} {p['bpm']:>5.0f} "
                f"{m_str[:8]:<8} {p['key'][:10]:<10} {p['bars']:>6d} {_fmt_mmss(p['est_duration_sec']):>6} "
                f"{p['clip_count']:>6d} {p['modified_date']:<10}"
            )
            raw_notes = str(p.get("notes") or "").strip()
            if raw_notes:
                first_line = next((ln.strip() for ln in raw_notes.splitlines() if ln.strip()), "")
                if first_line:
                    if len(first_line) > 105:
                        first_line = first_line[:102].rstrip() + "..."
                    lines.append(f"      ↳ {first_line}")
        mc = inv.get("meter_counts") or {}
        if mc:
            m_summary = ", ".join(f"{k} ({v})" for k, v in mc.items())
            note = "  <- kaikki 4/4:ssä!" if (len(uncol) >= 2 and list(mc.keys()) == ["4/4"]) else ""
            lines.append(f"  Tahtilajit: {m_summary}{note}")
    else:
        lines.append("\nKaikki biisit ovat jo albumeissa!")

    if c["seed_sources"] or c["sketch_empty"] or c["album_containers"]:
        parts: list[str] = []
        if c["seed_sources"]:
            parts.append(f"{c['seed_sources']} siemen-/lähdeprojektia (ei albumikatalogissa)")
        if c["sketch_empty"]:
            parts.append(f"{c['sketch_empty']} tyhjää/luonnosta (0 klippiä)")
        if c["album_containers"]:
            parts.append(f"{c['album_containers']} albumikansiota (*_album)")
        lines.append("\nMuut projektit: " + ", ".join(parts) + "  [näytä kaikki: --all]")

    lines.append("\nALBUMIT:")
    for a in inv["albums"]:
        st_s = f" — {a['status']}" if a["status"] else ""
        lines.append(f"  • {a['title']:<26} {a['track_count']:>2d} biisiä  ({_fmt_mmss(a['duration_sec'])}){st_s}")

    if show_all:
        if inv.get("seed_sources"):
            lines.append("\nSIEMEN- / LÄHDEPROJEKTIT (#project.seed):")
            for p in inv["seed_sources"]:
                lines.append(f"  ✦ {p['dir_name']:<26} {p['title'][:28]:<28} ({p['phrase_count']} fraasia, {p['clip_count']} klippiä)")
        if inv["sketch_empty"]:
            lines.append("\nTYHJÄT / LUONNOKSET (0 klippiä):")
            for p in inv["sketch_empty"]:
                lines.append(f"  - {p['dir_name']:<26} ({p['phrase_count']} fraasia, muokattu {p['modified_date']})")
        if inv["album_containers"]:
            lines.append("\nALBUMIKOONTIPROJEKTIT (*_album):")
            for p in inv["album_containers"]:
                lines.append(f"  - {p['dir_name']}")
        if inv["in_album"]:
            lines.append("\nJO ALBUMISSA:")
            for p in inv["in_album"]:
                m_str = _fmt_meter(p.get("time_sig", "4/4"), p.get("meters") or ())
                tag_mark = "◈" if str(p.get("album_tag") or "").strip() else "○"
                lines.append(f"  {tag_mark} {p['dir_name']:<26} [{m_str:<7}] -> {', '.join(p['albums'])}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    ap = argparse.ArgumentParser(description="Report Super Studio songs not yet placed in an album.")
    ap.add_argument("--projects-dir", type=Path, default=Path.home() / "super-studio-projects")
    ap.add_argument("--albums-dir", type=Path, default=repo_root / "albums")
    ap.add_argument("--all", action="store_true", help="Also list songs already in albums, empty sketches & *_album containers")
    ap.add_argument("--include-sketches", action="store_true", help="Include *_sketsialbumi folders when scanning albums")
    ap.add_argument("--sync-album-tags", action="store_true", help="Stamp canonical #project.album tags onto all matched projects")
    ap.add_argument("--dry-run", action="store_true", help="Preview --sync-album-tags changes without writing studio.json")
    ap.add_argument("--overwrite-album-tags", action="store_true", help="Replace existing #project.album instead of merging")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = ap.parse_args(argv)

    proj_root = args.projects_dir.expanduser().resolve()
    alb_root = args.albums_dir.expanduser().resolve()

    if args.sync_album_tags:
        res = sync_album_tags(
            proj_root,
            alb_root,
            include_sketches=args.include_sketches,
            dry_run=args.dry_run,
            overwrite=args.overwrite_album_tags,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            mode = "DRY-RUN " if res["dry_run"] else ""
            print(
                f"=== {mode}SYNC #project.album: {res['updated_count']} päivitetty | "
                f"{res['unchanged_count']} ennallaan | {res['unmatched_count']} ilman albumia ==="
            )
            for item in res["updated"]:
                old_s = f" (oli: {item['old_album']})" if item["old_album"] else ""
                print(f"  ◈ {item['dir_name']:<28} -> {item['new_album']}{old_s}")
        return 0

    inv = build_inventory(
        proj_root,
        alb_root,
        include_sketches=args.include_sketches,
    )
    if args.json:
        print(json.dumps(inv, indent=2, ensure_ascii=False))
    else:
        print(format_report(inv, show_all=args.all))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
