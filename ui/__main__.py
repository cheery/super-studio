"""CLI entry point: `python3 -m ui --project ~/super-studio-project --port 8787`."""
from __future__ import annotations

import argparse
from pathlib import Path

from .server import run_server


def main() -> None:
    ap = argparse.ArgumentParser(description="Launch Super Studio 3-Lens Web UI")
    ap.add_argument(
        "--project",
        type=Path,
        default=Path.home() / "super-studio-projects" / "default",
        help="Project directory storing studio.json and audio/ blobs",
    )
    ap.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8787, help="HTTP port (default: 8787)")
    args = ap.parse_args()
    run_server(args.project, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
