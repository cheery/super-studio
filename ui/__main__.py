"""CLI entry point: `python3 -m ui --project ~/super-studio-project [--gesso | --port 8787]`."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from .server import run_server


def main() -> None:
    ap = argparse.ArgumentParser(description="Launch Super Studio UI (Native Gesso or Legacy Web)")
    ap.add_argument(
        "--project",
        type=Path,
        default=Path.home() / "super-studio-projects" / "default",
        help="Project directory storing studio.json and audio/ blobs",
    )
    ap.add_argument(
        "--gesso",
        action="store_true",
        help="Launch native GPU Gesso v3 + Gestate Zero-GIL Audio Studio UI (SPEC-014)",
    )
    ap.add_argument("--host", type=str, default="127.0.0.1", help="HTTP bind host (default: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8787, help="HTTP port (default: 8787)")
    args = ap.parse_args()
    if args.gesso:
        os.environ.setdefault("GESSO_APP_ID", "super-studio")
        from .gesso_app import run_gesso_studio

        raise SystemExit(run_gesso_studio(args.project, clean_starter=True))
    run_server(args.project, host=args.host, port=args.port, clean_starter=True)


if __name__ == "__main__":
    main()
