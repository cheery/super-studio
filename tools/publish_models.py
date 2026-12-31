#!/usr/bin/env python3
"""Package production Super-Instrument 2.0 standalone neural models into a clean Hugging Face Model Pack (`cc-by-nc-sa-4.0`).

Packages the standalone Flow-Matching models (NOT LoRAs — those live in `super-studio-loras`)
into `~/super-studio-models` with SHA-256 checksums, `registry.json`, `README.md`, `LICENSE`,
and `.gitattributes`, excluding any personal voice recordings not listed in `voices/manifest.json`.

Usage:
  1. Build/refresh local model pack at ~/super-studio-models:
       python3 tools/publish_models.py --src ./models --out ~/super-studio-models
  2. Upload to Hugging Face Hub (`hf auth whoami` verified):
       hf upload henrituhola/super-studio-models ~/super-studio-models .
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LICENSE_ID = "cc-by-nc-sa-4.0"
DEFAULT_HF_REPO = "henrituhola/super-studio-models"

MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "finnish_svs_v3": {
        "file": "finnish_svs_v3.pt",
        "role": "vocal_svs",
        "params": "78.9M",
        "architecture": "OT-CFM ConvNeXt+RoPE DiT + Continuous Timbre Controls (Loudness/Effort/Breathiness) + Perceiver Timbre -> BigVGAN-v2 (44.1 kHz, 128-mel)",
        "languages": ["fi", "en", "de", "it", "es"],
        "metrics": "best_fi_val_loss=0.1816 (step 10k), whisper=-25.1dB/effort=0.60/breathy=0.37 -> belt=-17.3dB/effort=0.68/breathy=0.25",
        "description": (
            "Continuous Emotional Timbre Finnish SVS v3 model (`WRK-013` / `SPEC-070`). Warm-started with "
            "bit-exact 0.00e+00 identity from `finnish_svs_v2` and trained with GTSinger Pharyngeal + "
            "frame-level effort/breathiness conditioning for smooth whisper -> intimate -> full-power belt transitions."
        ),
        "recommended_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "expression_mode": "auto",
            "expression_strength": 0.55,
            "vocoder": "nvidia/bigvgan_v2_44khz_128band_512x",
        },
    },
    "finnish_svs_v2": {
        "file": "finnish_svs_v2.pt",
        "role": "vocal_svs",
        "params": "78.9M",
        "architecture": "OT-CFM ConvNeXt+RoPE DiT + Perceiver Zero-Shot Timbre Encoder -> BigVGAN-v2 (44.1 kHz, 128-mel)",
        "languages": ["fi", "en", "de", "it", "es"],
        "metrics": "finnish_val_loss=0.1913, exact_pitch=97.0%, med_cents=10.5-14.4c",
        "description": (
            "Production Finnish Singing Voice Synthesis (SVS 2.0) & Zero-Shot Voice Cloning model. "
            "Initialized from v1 (step 35k) and fine-tuned on a stratified mix of 44% Finnish Stage 5 "
            "singing, 31% real 48 kHz studio human singing (GTSinger with zero-pollution <pad> loss "
            "masking), and 25% 22-48 kHz Finnish speech. Renders dry, studio-mixable vocals in ~3.5s on Arc XPU."
        ),
        "recommended_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "expression_mode": "auto",
            "expression_strength": 0.55,
            "vocoder": "nvidia/bigvgan_v2_44khz_128band_512x",
        },
    },
    "finnish_svs_flow_expr_v2": {
        "file": "finnish_svs_flow_expr_v2.pt",
        "role": "vocal_expression",
        "params": "9.4M (7.4M F0 + 2.0M Dur)",
        "architecture": "OT-CFM FlowF0ExpressionPredictor + Beat-Locked FlowDurationPredictor",
        "languages": ["fi", "en", "de", "it", "es"],
        "metrics": "val_sustained_bias=13.7c, val_vibrato_std=72.9c",
        "description": (
            "Companion Flow-Matching singing expression predictor for `finnish_svs_v2`. Predicts "
            "natural 5-7 Hz vibrato, pitch scoops, portamento glides, and beat-locked phoneme durations."
        ),
        "recommended_params": {
            "expression_strength": 0.55,
            "expr_cfg": 1.6,
        },
    },
    "stem_synth_v2": {
        "file": "stem_synth_v2.pt",
        "role": "instrument_stem",
        "params": "58.9M",
        "architecture": "OT-CFM 13-Class MIDI-to-Stem (12 Pitched + Neural Drums) + Native Polyphonic MPE (pitch_frac/f0) + Sibling Band Context Mel -> BigVGAN-v2 (44.1 kHz, 128-mel)",
        "languages": [],
        "metrics": "best_val_loss=0.10804 (step 14k on L40S, 12,359 segments: Groove Drums + Slakh2100 Context + URMP MPE), violin_mpe_oct_fold=97.0%, ctx_piano_chroma=0.9867, ctx_bass_chroma=0.9253",
        "description": (
            "Stem Synth v2 (`WRK-007-full` / `SPEC-072`): adds expressive neural acoustic drums (Google Magenta Groove MIDI Dataset), "
            "native polyphonic MPE continuous pitch bends/slides/vibrato (URMP `torchfcpe` F0 + `SPEC-026` Note Shells), "
            "and cross-element sibling-band context conditioning (`mix - target_stem`) in < 1.3 GB VRAM alongside SVS."
        ),
        "recommended_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "tail_sec": 1.5,
            "vocoder": "nvidia/bigvgan_v2_44khz_128band_512x",
        },
    },
    "stem_synth_v1": {
        "file": "stem_synth_v1.pt",
        "role": "instrument_stem",
        "params": "58.5M",
        "architecture": "OT-CFM Polyphonic 88-Key MIDI-to-Stem ConvNeXt+RoPE DiT -> BigVGAN-v2 (44.1 kHz, 128-mel)",
        "languages": [],
        "metrics": "best_val_loss=0.1163 (step 20k), mean_chroma=0.898, piano=0.985, guitar=0.957, bass=0.924, woodwind=0.991, violin=0.990",
        "description": (
            "Lightweight 58.5M polyphonic MIDI-to-Stem Flow-Matching synthesizer trained on 24,136 dry "
            "MIDI-aligned studio segments (Slakh2100 + URMP) across 12 pitched instrument classes "
            "(piano, electric_piano, acoustic_guitar, electric_guitar, bass, violin, cello, strings, "
            "woodwind, brass, organ, synth_pad). Fits in < 1.2 GB VRAM alongside SVS 2.0."
        ),
        "recommended_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "tail_sec": 1.5,
            "vocoder": "nvidia/bigvgan_v2_44khz_128band_512x",
        },
    },
    "midi_to_score_v1": {
        "file": "midi_to_score_v1.pt",
        "role": "midi_to_score",
        "params": "6.11M",
        "architecture": "Bounded-Lookahead Streaming RoPE Transformer (14-D Note Features -> Local Tempo, 1/12 Straight+Triplet Subdiv, Duration, RH/LH Voice Split)",
        "languages": [],
        "metrics": "7.5ms CPU inference, val_bpm_mape=10.17%, subdiv=74.7%, dur=78.5%, voice=90.2% (105.6 vs 106.5 BPM, 48/48 RH/LH, 16/16 triplets)",
        "description": (
            "Pure-CPU Streaming MIDI-to-Score Partituuri Transcriber (`WRK-012` / `SPEC-071`) trained on "
            "1,067 human rubato ASAP classical performances + 288 Slakh2100 multi-instrument scores + triplet etudes. "
            "Recovers rubato tempo, exact straight & triplet notation, and two-hand voice separation with zero GPU contention."
        ),
        "recommended_params": {
            "device": "cpu",
            "split_voices": True,
        },
    },
    "gesture_controller_v1": {
        "file": "gesture_controller_v1.pt",
        "role": "gesture_controller",
        "params": "5.75M",
        "architecture": "OT-CFM 6-Channel 100 Hz Continuous Performance Controller (ConvNeXt+RoPE DiT)",
        "languages": [],
        "metrics": "best_val_loss=0.1270 (step 6k), vib_std=42.0c (GT 44.0c), amp_range=0.946 (GT 0.945)",
        "description": (
            "Synth-agnostic Neural Expressive Gesture Controller (`super-studio-gesture/v1`). Generates "
            "6 coupled 100 Hz physical performance curves (`pitch_dev_cents, amplitude, brightness, "
            "noisiness, onset_impulse, voicing`) across 6 instrument styles (vocal, bowed_strings, "
            "woodwind, brass, plucked_guitar, keyboard_synth) from rigid MIDI in ~238 ms / 10s on Arc XPU. "
            "Exports to JSON, CSV, 6-ch float32 CV WAV, NPZ, and Gestate `List Envelope`."
        ),
        "recommended_params": {
            "steps": 12,
            "cfg_scale": 1.8,
            "intensity": 0.65,
        },
    },
    "finnish_svs_v1": {
        "file": "finnish_svs_v1.pt",
        "role": "vocal_svs_legacy",
        "params": "78.9M",
        "architecture": "OT-CFM ConvNeXt+RoPE DiT (v1, 40k steps)",
        "languages": ["fi"],
        "metrics": "mean_whisper_cer=8.12%, exact_pitch=96.2%",
        "description": (
            "Original v1 Finnish Flow-Matching SVS checkpoint (40k steps on Finnish speech + Stage 5 "
            "distilled singing). Retained for reproducibility alongside `finnish_svs_v2`."
        ),
        "recommended_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "expression_mode": "learned",
        },
    },
    "finnish_svs_expr_v1": {
        "file": "finnish_svs_expr_v1.pt",
        "role": "vocal_expression_legacy",
        "params": "0.61M",
        "architecture": "Lightweight ConvNeXt Pitch Expression Predictor (v1)",
        "languages": ["fi"],
        "metrics": "trained in 75s on 1,129 distilled Finnish singing clips",
        "description": "Legacy lightweight v1 pitch expression predictor (used by `expression_mode='learned'`).",
        "recommended_params": {
            "expression_strength": 1.0,
        },
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_model_card(registry: dict[str, Any]) -> str:
    rows = []
    for name, info in registry["models"].items():
        mb = round(info["bytes"] / (1024 * 1024), 1)
        rows.append(
            f"| `{info['file']}` | `{info['role']}` | {info['params']} | {mb} MB | {info['metrics']} |"
        )
    table = "\n".join(rows)
    n_voices = len(registry.get("voices", []))
    synths = registry.get("wasm_synths", [])
    fxs = registry.get("wasm_fx", [])
    synth_rows = "\n".join(
        f"| `{c['id']}` | {c['name']} | `{c['family']}` | {c['channels']}ch | {len(c['presets'])} presets | {c['wasm_kb']:.1f} KB |"
        for c in synths
    )
    fx_rows = "\n".join(
        f"| `{c['id']}` | {c['name']} | `{c['family']}` | {c['channels']}ch | {len(c['knobs'])} knobs | {c['wasm_kb']:.1f} KB |"
        for c in fxs
    )
    wasm_section = ""
    if synths or fxs:
        wasm_section = f"""
## Gestate WASM Synth Cartridges (`wasm/`, {len(synths)} instruments)

Zero-dependency portable WebAssembly physical-modeling, subtractive, chiptune, acoustic, and experimental synthesizers (`source.ges` + compiled `synth.wasm` + `cartridge.json` + shareable `.sswasm.zip` bundles):

| Cartridge ID | Name | Family | Channels | Presets | WASM Size |
|---|---|---|---|---|---|
{synth_rows}

## Gestate WASM Audio FX Cartridges (`wasm_fx/`, {len(fxs)} effects)

Portable WebAssembly studio & creative audio effects (`source.ges` + compiled `fx.wasm` + `cartridge.json` + shareable `.sswasm.zip` bundles):

| Cartridge ID | Name | Family | Channels | Knobs | WASM Size |
|---|---|---|---|---|---|
{fx_rows}
"""
    return f"""---
license: {LICENSE_ID}
language:
  - fi
  - en
  - de
  - it
  - es
tags:
  - audio
  - music
  - flow-matching
  - singing-voice-synthesis
  - svs
  - midi-to-audio
  - synthesizer
  - wasm
  - physical-modeling
  - audio-effects
  - expressive-control
  - finnish
  - super-studio
---

# Super Studio Models (`super-studio-models`)

Standalone lightweight **Super-Instrument 2.0** Flow-Matching & Transformer neural models plus all **{len(synths)} Gestate WASM Synth Cartridges** and **{len(fxs)} Gestate WASM Audio FX Cartridges** for **Super Studio** (and external synthesizers like **Gestate**):
- **Finnish SVS v3 (`finnish_svs_v3.pt` + `finnish_svs_flow_expr_v2.pt`)** — 78.9M dry studio Finnish singing with continuous whisper → intimate → belt timbre control & zero-shot voice cloning.
- **Stem Synth v2 (`stem_synth_v2.pt`)** — 58.9M polyphonic MIDI-to-Stem synthesizer across 12 pitched instruments + expressive neural acoustic drums, native MPE pitch-bend/vibrato, and band-context conditioning.
- **Streaming MIDI-to-Score Transcriber (`midi_to_score_v1.pt`)** — 6.11M pure-CPU (`7.5 ms`) rubato/triplet/RH-LH score transcriber.
- **Neural Expressive Gesture Controller (`gesture_controller_v1.pt`)** — 5.75M MIDI → 6-channel 100 Hz continuous control signal generator (`pitch_dev_cents, amplitude, brightness, noisiness, onset_impulse, voicing`).
- **Gestate WASM Synth & FX Library (`wasm/` + `wasm_fx/`, {len(synths)} synths + {len(fxs)} FX)** — pure CPU WebAssembly instruments (Baroque & Gothic Cathedral Pipe Organ, Living Stereo Drums, Concert Violin, Erhu, Ocarina, Harmonica, Rhodes, Moog Sub, Acid 303, C64/NES Chip, Cathedral Choir, War Brass, Marimba, Tuba, etc.) and 14 creative FX cartridges (`Shimmer Hall`, `Tape Memory 5s`, `Leslie Rotary`, `Beat Repeat`, `Waterdrop FX`, `Chalk Bow`, `Robot Voice`, `Jet Flanger`, `Spring Tank`, `8-Bit Crush`, `Posterize`, etc.).
- **Curated Studio Voice References (`voices/`, {n_voices} clips)** — public dataset reference clips for zero-shot singer selection.

> Note: ACE-Step 1.5 PEFT LoRA adapters live separately in [`henrituhola/super-studio-loras`](https://huggingface.co/henrituhola/super-studio-loras).

## Included Neural Models

| Checkpoint | Role | Params | Size | Measured Highlights |
|---|---|---|---|---|
{table}
{wasm_section}
All mel-domain models target the frozen pretrained **`nvidia/bigvgan_v2_44khz_128band_512x`** vocoder (44.1 kHz, 128 Slaney mel bands, MIT license) and run comfortably together in `< 2.5 GB` VRAM locally (e.g., Intel Arc XPU / consumer GPU / CPU).

## Quick Install & Usage

Download directly into `~/super-studio-models` (automatically discovered by `super-studio` — including all `.pt` models, `voices/`, `wasm/` synths, and `wasm_fx/` effects):

```bash
hf download {DEFAULT_HF_REPO} --local-dir ~/super-studio-models
```

Or download only the lightweight `< 3 MB` Gestate WASM Synth & FX cartridge library:

```bash
hf download {DEFAULT_HF_REPO} --include "wasm/*" --include "wasm_fx/*" --local-dir ~/super-studio-models
```

Or generate 6-channel 100 Hz expressive synth gestures directly from any MIDI file:

```bash
python3 -m engine.gesture_engine --midi melody.mid --style bowed_strings --out-prefix /tmp/violin_ctrl
# Writes: .gesture.json, .gesture.csv, .gesture.wav (6-ch float32 CV), .gesture.ges (Gestate List Envelope)
```

## License & Dataset Attribution

Released under **CC-BY-NC-SA 4.0** (`{LICENSE_ID}`) to honor the non-commercial ShareAlike terms of upstream studio singing and orchestral training datasets:

- **Vocoder (external pretrained):** NVIDIA BigVGAN-v2 (`nvidia/bigvgan_v2_44khz_128band_512x`, `MIT`)
- **Finnish Speech (22–48 kHz):** Mozilla Common Voice 22.0 (`CC0`), EuroSpeech-24kHz (`CC-BY-4.0`), CSS10 Finnish (`CC0`)
- **Studio Singing (48 kHz):** GTSinger (`CC-BY-NC-SA-4.0`) + distilled Stage 5 Finnish singing (`CC-BY-NC-SA-4.0`)
- **Solo & Multitrack Instruments:** URMP (`CC-BY-NC`), Slakh2100 (`CC-BY-4.0`)
- **Acoustic Drums & Rubato Performances:** Google Magenta Groove MIDI Dataset (`CC-BY-4.0`), ASAP Dataset (`CC-BY-NC-SA-4.0`)
"""


def _pack_wasm_dir(src_sub: Path, dst_sub: Path, *, kind: str) -> list[dict[str, Any]]:
    """Copy clean Gestate WASM cartridges (`cartridge.json`, `*.wasm`, `source.ges`) + build `.sswasm.zip` bundles."""
    if not src_sub.is_dir():
        return []
    if dst_sub.exists():
        shutil.rmtree(dst_sub)
    dst_sub.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for cdir in sorted(p for p in src_sub.iterdir() if p.is_dir() and not p.name.startswith(".")):
        cj = cdir / "cartridge.json"
        if not cj.is_file():
            continue
        meta = json.loads(cj.read_text(encoding="utf-8"))
        cid = str(meta.get("id") or cdir.name).strip()
        wasm_meta = meta.get("wasm") or {}
        wasm_fn = str(wasm_meta.get("file") or ("fx.wasm" if kind == "fx" else "synth.wasm"))
        wasm_src = cdir / wasm_fn
        if not wasm_src.is_file():
            continue
        out_cdir = dst_sub / cid
        out_cdir.mkdir(parents=True, exist_ok=True)
        keep_files = ["cartridge.json", wasm_fn]
        if (cdir / "source.ges").is_file():
            keep_files.append("source.ges")
        for fn in keep_files:
            shutil.copy2(cdir / fn, out_cdir / fn)
        zpath = dst_sub / f"{cid}.sswasm.zip"
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fn in keep_files:
                zf.write(out_cdir / fn, arcname=fn)
        entries.append(
            {
                "id": cid,
                "name": str(meta.get("name") or cid),
                "family": str(meta.get("family") or ("fx" if kind == "fx" else "synth")),
                "channels": int(wasm_meta.get("channels", 1)),
                "wasm_file": f"{dst_sub.name}/{cid}/{wasm_fn}",
                "zip_file": f"{dst_sub.name}/{cid}.sswasm.zip",
                "wasm_kb": round(wasm_src.stat().st_size / 1024.0, 1),
                "wasm_sha256": sha256_file(wasm_src),
                "knobs": [str(k.get("id", "")) for k in (meta.get("knobs") or []) if isinstance(k, dict)],
                "presets": [str(p.get("id", "")) for p in (meta.get("presets") or []) if isinstance(p, dict)],
                "license": str(meta.get("license") or LICENSE_ID),
            }
        )
    print(f"[pack] {dst_sub.name}/ ({len(entries)} cartridges + .sswasm.zip bundles)", flush=True)
    return entries


def build_pack(src_dir: Path, out_dir: Path, *, include_legacy: bool = True) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    registry: dict[str, Any] = {
        "schema_version": "super-studio-models-v1",
        "license": LICENSE_ID,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "models": {},
        "voices": [],
        "wasm_synths": [],
        "wasm_fx": [],
    }

    for name, spec in MODEL_CATALOG.items():
        if not include_legacy and "legacy" in spec["role"]:
            continue
        s_file = src_dir / spec["file"]
        if not s_file.is_file():
            print(f"[pack skip] missing {s_file}", flush=True)
            continue
        d_file = out_dir / spec["file"]
        shutil.copy2(s_file, d_file)
        size = d_file.stat().st_size
        registry["models"][name] = {
            "file": spec["file"],
            "role": spec["role"],
            "params": spec["params"],
            "architecture": spec["architecture"],
            "languages": spec["languages"],
            "metrics": spec["metrics"],
            "license": LICENSE_ID,
            "description": spec["description"],
            "recommended_params": spec["recommended_params"],
            "bytes": size,
            "sha256": sha256_file(d_file),
        }
        print(f"[pack] {spec['file']:30s} -> {d_file} ({size / (1024*1024):.1f} MB)", flush=True)

    # Copy ONLY the curated public dataset voices listed in voices/manifest.json (never personal recordings!)
    src_voices = src_dir / "voices"
    manifest_p = src_voices / "manifest.json"
    if manifest_p.is_file():
        dst_voices = out_dir / "voices"
        dst_voices.mkdir(parents=True, exist_ok=True)
        items = json.loads(manifest_p.read_text(encoding="utf-8"))
        kept_manifest = []
        for item in items:
            fn = str(item.get("file", "")).strip()
            sf = src_voices / fn
            if not fn or not sf.is_file():
                continue
            df = dst_voices / fn
            shutil.copy2(sf, df)
            kept_manifest.append(item)
            registry["voices"].append(
                {
                    "id": item.get("id", df.stem),
                    "file": f"voices/{fn}",
                    "source": item.get("source", "dataset"),
                    "bytes": df.stat().st_size,
                    "sha256": sha256_file(df),
                }
            )
        (dst_voices / "manifest.json").write_text(
            json.dumps(kept_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"[pack] voices/ ({len(kept_manifest)} curated dataset references; personal clips excluded)", flush=True)

    # Package all Gestate WASM Synth (`wasm/`) and Audio FX (`wasm_fx/`) cartridges
    registry["wasm_synths"] = _pack_wasm_dir(src_dir / "wasm", out_dir / "wasm", kind="synth")
    registry["wasm_fx"] = _pack_wasm_dir(src_dir / "wasm_fx", out_dir / "wasm_fx", kind="fx")

    (out_dir / "registry.json").write_text(json.dumps(registry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "README.md").write_text(build_model_card(registry), encoding="utf-8")
    (out_dir / "LICENSE").write_text(
        "Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0)\n\n"
        "Full legal code: https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode\n\n"
        "You are free to:\n"
        "  - Share: copy and redistribute the material in any medium or format\n"
        "  - Adapt: remix, transform, and build upon the material\n\n"
        "Under the following terms:\n"
        "  - Attribution: You must give appropriate credit, provide a link to the license, and indicate if changes were made.\n"
        "  - NonCommercial: You may not use the material for commercial purposes.\n"
        "  - ShareAlike: If you remix, transform, or build upon the material, you must distribute your contributions under the same license.\n",
        encoding="utf-8",
    )
    (out_dir / ".gitattributes").write_text(
        "*.pt filter=lfs diff=lfs merge=lfs -text\n"
        "*.safetensors filter=lfs diff=lfs merge=lfs -text\n"
        "*.flac filter=lfs diff=lfs merge=lfs -text\n"
        "*.wav filter=lfs diff=lfs merge=lfs -text\n",
        encoding="utf-8",
    )
    print(f"[pack] Wrote registry.json + README.md + LICENSE (license={LICENSE_ID}) in {out_dir}", flush=True)
    return registry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Package Super Studio standalone Flow-Matching models for Hugging Face Hub.")
    ap.add_argument("--src", type=Path, default=Path(__file__).resolve().parent.parent / "models")
    ap.add_argument("--out", type=Path, default=Path.home() / "super-studio-models")
    ap.add_argument("--no-legacy", action="store_true", help="Exclude v1 legacy SVS checkpoints")
    args = ap.parse_args(argv)

    build_pack(args.src.expanduser(), args.out.expanduser(), include_legacy=not args.no_legacy)
    return 0


if __name__ == "__main__":
    sys.exit(main())
