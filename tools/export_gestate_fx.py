#!/usr/bin/env python3
"""Compile & install a Gestate `.ges` audio effect as a Super Studio WASM FX Cartridge (`WRK-037`).

Usage:
    python3 tools/export_gestate_fx.py models/wasm_fx/gestate_shimmer_reverb_v1/source.ges --zip

Conventions inside `.ges`:
    - Metadata comments at top of file:
        # @id: gestate_shimmer_reverb_v1
        # @name: Shimmer Hall
        # @category: reverb
        # @tail_sec: 2.4
        # @knob.<name>: label=Wet, default=0.32, min=0.0, max=1.0, step=0.05
    - Audio input channels named `inL` (and optional `inR` for stereo input):
        inLChan : Chan Float
        inLChan = chan
        inL : Sig Float
        inL = 0.0 ::: mkSig (wait inLChan)
    - Stereo output: `sound : Sig Stereo` (`zip Stereo outL outR`) or mono `sound : Sig Float`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GESTATE_DIR = Path.home() / "gestate"
DEFAULT_OUT_ROOT = REPO_ROOT / "models" / "wasm_fx"

FX_FORMAT = "super-studio-wasm-fx/v1"
FX_ABI = "gestate-fx-block-v1"


def _snake_id(text: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text.strip())
    s = re.sub(r"[^A-Za-z0-9_.\-]+", "_", s).strip("_").lower()
    return s or "fx_cartridge"


def _human_label(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name.strip())
    return " ".join(w.capitalize() for w in re.split(r"[_\-\s]+", s) if w) or name


def _parse_header_meta(src: str) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    meta: dict[str, str] = {}
    knob_meta: dict[str, dict[str, str]] = {}
    for line in src.splitlines():
        s = line.strip()
        if not s:
            continue
        if not s.startswith("#"):
            break
        m = re.match(r"^#+\s*@([A-Za-z0-9_.\-]+)\s*:\s*(.+?)\s*$", s)
        if not m:
            continue
        k = m.group(1).lower()
        v = m.group(2).strip()
        if k.startswith("knob."):
            kid = k[len("knob.") :]
            kv: dict[str, str] = {}
            for part in v.split(","):
                if "=" in part:
                    pk, pv = part.split("=", 1)
                    kv[pk.strip().lower()] = pv.strip()
            knob_meta[kid] = kv
        else:
            meta[k] = v
    return meta, knob_meta


def _compile_inside_gestate(
    ges_path: Path,
    out_dir: Path,
    *,
    gestate_dir: Path,
    rate: int,
    opt: str,
    cartridge_id: str | None,
    name: str | None,
    category: str | None,
    tail_sec: float | None,
    make_zip: bool,
) -> int:
    # Run compilation using Gestate's Python environment (has `gestate` + LLVM/clang toolchain)
    gestate_py = gestate_dir / ".venv" / "bin" / "python"
    if not gestate_py.is_file():
        gestate_py = Path(sys.executable)

    helper_code = r"""
import hashlib, json, re, sys, zipfile
from pathlib import Path
from gestate import audiollvm, audiospans, audiowasm, online
from gestate.notes import read

args = json.loads(sys.argv[1])
ges_path = Path(args["ges_path"]).resolve()
out_dir = Path(args["out_dir"]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)
rate = int(args["rate"])
opt = str(args["opt"])

why = audiowasm.missing()
if why is not None:
    raise RuntimeError(why)

src = read(ges_path)
sites, graph = audiospans.located(src, rate=rate)
built_wasm = audiowasm.build(graph, out_dir, opt=opt)
final_wasm = out_dir / "fx.wasm"
built_wasm.replace(final_wasm)
for stray in out_dir.glob("synth*"):
    if stray != final_wasm:
        stray.unlink(missing_ok=True)

wasm_bytes = final_wasm.read_bytes()
wasm_sha = hashlib.sha256(wasm_bytes).hexdigest()
imports = sorted({n for _, n in audiowasm.imports_of(final_wasm)})
sources = graph.control_sources()
slot_types = [n.type_ for n in sources]
state_bytes = 8 * (1 + sum(audiollvm._slots(graph, n) for n in graph.nodes))
out_channels = int(audiollvm.out_channels(graph))
raw_knobs = online.knobs(src, graph, sites)

print(json.dumps({
    "ok": True,
    "wasm_sha": wasm_sha,
    "imports": imports,
    "slot_count": max(1, len(sources)),
    "slot_types": slot_types or ["Float"],
    "state_bytes": state_bytes,
    "out_channels": out_channels,
    "raw_knobs": raw_knobs,
}))
"""
    payload = json.dumps({
        "ges_path": str(ges_path),
        "out_dir": str(out_dir),
        "rate": int(rate),
        "opt": opt,
    })
    proc = subprocess.run(
        [str(gestate_py), "-c", helper_code, payload],
        cwd=str(gestate_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or proc.stdout)
        return proc.returncode

    info = json.loads(proc.stdout.strip().splitlines()[-1])
    src = ges_path.read_text(encoding="utf-8")
    meta, knob_meta = _parse_header_meta(src)

    in_l_slot: int | None = None
    in_r_slot: int | None = None
    user_knobs: list[dict] = []

    for rk in info["raw_knobs"]:
        kname = str(rk["name"])
        klow = kname.lower()
        slot = int(rk["slot"])
        if klow in ("inl", "in_l", "inputl", "audioin", "in"):
            in_l_slot = slot
            continue
        if klow in ("inr", "in_r", "inputr"):
            in_r_slot = slot
            continue
        kid = _snake_id(kname)
        km = knob_meta.get(kid) or knob_meta.get(klow) or {}
        vtype = str(rk.get("type", "Float"))
        k_default = float(km.get("default", rk.get("init") if rk.get("init") is not None else 0.5))
        k_min = float(km.get("min", rk.get("low", 0.0)))
        k_max = float(km.get("max", rk.get("high", 1.0)))
        if k_max <= k_min:
            k_min, k_max = 0.0, 1.0
        k_step = float(km.get("step", 1.0 if vtype == "Int" else round((k_max - k_min) / 20.0, 4)))
        k_label = km.get("label") or _human_label(kid)
        user_knobs.append({
            "slot": slot,
            "id": kid,
            "label": k_label,
            "default": max(k_min, min(k_max, k_default)),
            "min": k_min,
            "max": k_max,
            "step": max(0.001, k_step),
            "curve": km.get("curve", "linear"),
            "type": vtype,
        })

    if in_l_slot is None:
        sys.stderr.write(f"Error: No audio input channel (`inL`) found in {ges_path}\n")
        return 2

    in_channels = 2 if in_r_slot is not None else 1
    cid = _snake_id(cartridge_id or meta.get("id") or out_dir.name or ges_path.stem)
    disp_name = name or meta.get("name") or _human_label(cid)
    cat = (category or meta.get("category") or "fx").strip().lower()
    t_sec = float(tail_sec if tail_sec is not None else meta.get("tail_sec", 0.5))

    manifest = {
        "format": FX_FORMAT,
        "id": cid,
        "name": disp_name,
        "category": cat,
        "author": meta.get("author") or "henrituhola",
        "license": meta.get("license") or "cc-by-nc-sa-4.0",
        "version": meta.get("version") or "1.0.0",
        "default_tail_sec": max(0.0, t_sec),
        "wasm": {
            "file": "fx.wasm",
            "sha256": info["wasm_sha"],
            "abi": FX_ABI,
            "sample_rate": int(rate),
            "in_channels": in_channels,
            "out_channels": int(info["out_channels"]),
            "in_l_slot": in_l_slot,
            "in_r_slot": in_r_slot if in_r_slot is not None else -1,
            "state_bytes": int(info["state_bytes"]),
            "slot_count": int(info["slot_count"]),
            "slot_types": info["slot_types"],
            "imports": info["imports"],
        },
        "knobs": user_knobs,
    }
    (out_dir / "cartridge.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    src_dst = out_dir / "source.ges"
    if src_dst.resolve() != ges_path.resolve():
        src_dst.write_text(src, encoding="utf-8")

    if make_zip:
        zp = out_dir.parent / f"{cid}.sswasmfx.zip"
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname in ("cartridge.json", "fx.wasm", "source.ges"):
                zf.write(out_dir / fname, arcname=f"{cid}/{fname}")

    # Strict validation via Super Studio's own loader!
    sys.path.insert(0, str(REPO_ROOT))
    from engine.wasm_fx import load_fx_cartridge

    cart = load_fx_cartridge(out_dir)
    kb = cart.wasm_path.stat().st_size / 1024.0
    print(
        f"Verified FX cartridge `{cart.id}` ({cart.name}): "
        f"{kb:.1f} KB, {cart.in_channels}in->{cart.out_channels}out, "
        f"slots={cart.slot_count}, knobs={[k.id for k in cart.knobs]}, tail={cart.default_tail_sec}s"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compile & install a Gestate .ges audio FX as a Super Studio WASM FX Cartridge.")
    ap.add_argument("ges_file", type=Path)
    ap.add_argument("--id", dest="cartridge_id", default=None)
    ap.add_argument("--name", default=None)
    ap.add_argument("--category", default=None)
    ap.add_argument("--tail", type=float, default=None)
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--opt", default="-O2")
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    ap.add_argument("--gestate-dir", type=Path, default=DEFAULT_GESTATE_DIR)
    ap.add_argument("--zip", action="store_true")
    args = ap.parse_args(argv)

    ges_file = args.ges_file.expanduser().resolve()
    if not ges_file.is_file():
        print(f"Error: Gestate FX source not found: {ges_file}", file=sys.stderr)
        return 2

    src = ges_file.read_text(encoding="utf-8")
    meta, _ = _parse_header_meta(src)
    cid = _snake_id(args.cartridge_id or meta.get("id") or (ges_file.parent.name if ges_file.stem == "source" else ges_file.stem))
    out_dir = args.out_root.expanduser().resolve() / cid

    return _compile_inside_gestate(
        ges_file,
        out_dir,
        gestate_dir=args.gestate_dir.expanduser().resolve(),
        rate=args.rate,
        opt=args.opt,
        cartridge_id=cid,
        name=args.name,
        category=args.category,
        tail_sec=args.tail,
        make_zip=args.zip,
    )


if __name__ == "__main__":
    raise SystemExit(main())
