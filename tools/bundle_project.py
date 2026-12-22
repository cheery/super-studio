#!/usr/bin/env python3
"""Check compatibility or freeze any Super Studio project into a self-contained bundle (`WRK-034`).

Examples:
  # Read-only check of a single project
  python3 tools/bundle_project.py ~/super-studio-projects/musiikki_elaa --check

  # Read-only compatibility audit of ALL projects under a directory
  python3 tools/bundle_project.py --check-all ~/super-studio-projects

  # Freeze a project in-place (assets/ + wasm/ + wasm_fx/ + relative paths + bundle_manifest.json)
  python3 tools/bundle_project.py ~/super-studio-projects/kokeilu3_kaleidoskooppi

  # Freeze + export a portable .zip archive
  python3 tools/bundle_project.py ~/super-studio-projects/kokeilu3_kaleidoskooppi --zip
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import ProvenanceGraph
from engine.bundle import audit_project, bundle_project


def _check_one(pdir: Path) -> bool:
    sj = pdir / "studio.json"
    if not sj.is_file():
        print(f"[FAIL] {pdir}: missing studio.json")
        return False
    try:
        g = ProvenanceGraph.load_json(sj)
    except Exception as exc:
        print(f"[FAIL] {pdir}: load_json failed: {exc}")
        return False
    rep = audit_project(pdir, g)
    status = "SELF-CONTAINED" if rep.is_self_contained else "NEEDS-BUNDLE"
    if rep.missing_audio_blobs or rep.missing_reference_paths:
        status = "MISSING-FILES"
    print(
        f"[{status:14s}] {pdir.name:28s} | {rep.schema_version} | "
        f"{rep.node_count:3d} nodes | blobs={rep.audio_blobs_referenced:2d} "
        f"(miss={len(rep.missing_audio_blobs)}) | ext_ref={len(rep.external_reference_paths)} "
        f"| wasm={len(rep.unbundled_wasm_synths)} | wfx={len(rep.unbundled_wasm_fx)}"
    )
    for w in rep.warnings:
        print(f"    WARN: {w}")
    return not rep.missing_audio_blobs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Super Studio project compatibility check & self-contained bundler")
    ap.add_argument("target", type=Path, help="Project directory (or root directory with --check-all)")
    ap.add_argument("--check", action="store_true", help="Read-only compatibility & self-containment check")
    ap.add_argument("--check-all", action="store_true", help="Recursively check every studio.json under target")
    ap.add_argument("--zip", nargs="?", const="", default=None, help="Also export a portable .zip archive")
    args = ap.parse_args(argv)

    target = args.target.expanduser().resolve()
    if args.check_all:
        sjs = sorted(target.rglob("studio.json"))
        if not sjs:
            print(f"No studio.json files found under {target}")
            return 1
        ok_all = True
        for sj in sjs:
            if not _check_one(sj.parent):
                ok_all = False
        print(f"Checked {len(sjs)} project(s): {'ALL LOADED OK' if ok_all else 'SOME HAD MISSING FILES'}")
        return 0 if ok_all else 1

    if args.check:
        return 0 if _check_one(target) else 1

    sj = target / "studio.json"
    if not sj.is_file():
        print(f"Error: {sj} not found", file=sys.stderr)
        return 2
    g = ProvenanceGraph.load_json(sj)
    export_zip = args.zip is not None
    zip_path = Path(args.zip).expanduser().resolve() if (args.zip is not None and args.zip != "") else None
    res = bundle_project(target, g, export_zip=export_zip, zip_path=zip_path)
    print(
        f"[BUNDLED] {target}\n"
        f"  assets copied     : {res.assets_copied}\n"
        f"  paths relativized : {res.paths_relativized}\n"
        f"  wasm bundled      : {res.wasm_bundled}\n"
        f"  wasm_fx bundled   : {res.wasm_fx_bundled}\n"
        f"  manifest          : {res.manifest_path}"
    )
    if res.zip_path:
        print(f"  zip archive       : {res.zip_path}")
    for w in res.warnings:
        print(f"  WARN: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
