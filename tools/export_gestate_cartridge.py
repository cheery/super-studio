#!/usr/bin/env python3
"""Export a Gestate `.ges` synth into Super Studio's `models/wasm/<id>/` cartridge library (`WRK-014`).

Usage:
    python3 tools/export_gestate_cartridge.py ~/gestate/examples/cartridges/violin_cartridge.ges
    python3 tools/export_gestate_cartridge.py ~/gestate/examples/cartridges/drumkit_cartridge.ges --zip
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GESTATE_DIR = Path.home() / "gestate"
DEFAULT_OUT_ROOT = REPO_ROOT / "models" / "wasm"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compile & install a Gestate .ges synth as a Super Studio WASM Cartridge.")
    ap.add_argument("ges_file", type=Path)
    ap.add_argument("--id", dest="cartridge_id", default=None, help="Cartridge ID (defaults to @id header or stem)")
    ap.add_argument("--name", default=None, help="Display name override")
    ap.add_argument("--style", default=None, help="Default gesture style override")
    ap.add_argument("--tail", type=float, default=None, help="Default tail_sec override")
    ap.add_argument("--rate", type=int, default=48000, help="Sample rate (default 48000)")
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    ap.add_argument("--gestate-dir", type=Path, default=DEFAULT_GESTATE_DIR)
    ap.add_argument("--zip", action="store_true", help="Also produce a shareable <id>.sswasm.zip bundle")
    args = ap.parse_args(argv)

    ges_file = args.ges_file.expanduser().resolve()
    if not ges_file.is_file():
        print(f"Error: Gestate source not found: {ges_file}", file=sys.stderr)
        return 2

    gestate_dir = args.gestate_dir.expanduser().resolve()
    gestate_py = gestate_dir / ".venv" / "bin" / "python"
    if not gestate_py.is_file():
        gestate_py = Path(sys.executable)

    # Peek @id directive if --id not given so target folder name matches cartridge id
    cid = args.cartridge_id
    if not cid:
        for line in ges_file.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("#") and "@id:" in s.lower():
                cid = s.split(":", 1)[1].strip()
                break
        cid = cid or ges_file.stem

    out_dir = args.out_root.expanduser().resolve() / cid
    cmd = [
        str(gestate_py),
        "-m",
        "gestate.cartridge",
        str(ges_file),
        "-o",
        str(out_dir),
        "--id",
        cid,
        "--rate",
        str(args.rate),
    ]
    if args.name:
        cmd += ["--name", args.name]
    if args.style:
        cmd += ["--style", args.style]
    if args.tail is not None:
        cmd += ["--tail", str(args.tail)]
    if args.zip:
        cmd.append("--zip")

    proc = subprocess.run(cmd, cwd=str(gestate_dir), check=False)
    if proc.returncode != 0:
        return proc.returncode

    # Validate the exported cartridge with Super Studio's own strict loader!
    sys.path.insert(0, str(REPO_ROOT))
    from engine.wasm_cartridge import load_cartridge

    cart = load_cartridge(out_dir)
    wasm_kb = cart.wasm_path.stat().st_size / 1024.0
    print(
        f"Verified cartridge `{cart.id}` ({cart.name}): "
        f"{wasm_kb:.1f} KB, mode={cart.polyphony_mode}, slots={cart.slot_count}, "
        f"bindings={len(cart.gesture_bindings)}, knobs={len(cart.knobs)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
