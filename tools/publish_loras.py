#!/usr/bin/env python3
"""Package production Super-Instrument LoRAs into a clean Hugging Face Model Pack (`cc-by-nc-sa-4.0`).

Usage:
  1. Build/refresh local model pack at ~/super-studio-loras:
       python3 tools/publish_loras.py --src ~/daw/loras --out ~/super-studio-loras
  2. Upload to Hugging Face Hub (after `hf auth login` or setting HF_TOKEN):
       cd ~/super-studio-loras && hf upload henrituhola/super-studio-loras .
     or via this script:
       python3 tools/publish_loras.py --out ~/super-studio-loras --upload henrituhola/super-studio-loras
       python3 tools/publish_loras.py --out ~/super-studio-loras --upload henrituhola/super-studio-loras --private
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LICENSE_ID = "cc-by-nc-sa-4.0"
DEFAULT_HF_REPO = "henrituhola/super-studio-loras"

PACK_CATALOG: dict[str, dict[str, Any]] = {
    "stage5_fi_vocal_xl": {
        "role": "vocal",
        "base_model": "acestep-v15-xl-base",
        "languages": ["fi", "en", "de", "it", "es"],
        "has_lyric_encoder_lora": True,
        "description": (
            "Joint Dual-LoRA (model.encoder.lyric_encoder + model.decoder) trained on 6,920 high-bandwidth "
            "(22-48 kHz) multi-speaker Finnish speech clips + 48 kHz GTSinger studio singing. "
            "Reduces Finnish singing Whisper CER from 70.9% -> 2.53%."
        ),
        "recommended_params": {
            "steps": 32,
            "guidance_scale": 2.6,
            "decoder_scale": 0.82,
            "lyric_lora_scale": 1.0,
            "default_tag": "[Chorus]",
            "spoken_tag": "[Spoken Word]",
            "spoken_decoder_scale": 0.70,
            "spoken_guidance_scale": 2.4,
            "use_adg": True,
            "shift": 3.0,
        },
        "files": [
            "adapter_config.json",
            "adapter_model.safetensors",
            "summary.json",
            "lyric_encoder_lora/adapter_config.json",
            "lyric_encoder_lora/adapter_model.safetensors",
        ],
    },
    "stage2_turbo_super": {
        "role": "instrument",
        "base_model": "acestep-v15-turbo",
        "languages": [],
        "has_lyric_encoder_lora": False,
        "description": (
            "Fast 8-step 2B Turbo Super-Instrument LoRA trained on URMP, GuitarSet, and melodic Slakh2100 "
            "for clean dry solo instrument rendering (piano, bass, strings, guitar, brass, harpsichord)."
        ),
        "recommended_params": {
            "steps": 8,
            "guidance_scale": 1.0,
            "decoder_scale": 1.0,
            "use_adg": False,
            "shift": 3.0,
        },
        "files": [
            "adapter_config.json",
            "adapter_model.safetensors",
        ],
    },
    "stage2_xl_super": {
        "role": "instrument",
        "base_model": "acestep-v15-xl-base",
        "languages": [],
        "has_lyric_encoder_lora": False,
        "description": (
            "High-quality 4B XL Super-Instrument LoRA trained on 48 kHz URMP, GuitarSet, Slakh2100, and GTSinger "
            "(also serves as the clean 48 kHz warm-start base for Stage 5)."
        ),
        "recommended_params": {
            "steps": 24,
            "guidance_scale": 2.0,
            "decoder_scale": 1.0,
            "use_adg": True,
            "shift": 3.0,
        },
        "files": [
            "adapter_config.json",
            "adapter_model.safetensors",
            "summary.json",
        ],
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
    for name, info in registry["adapters"].items():
        mb = round(info["total_bytes"] / (1024 * 1024), 1)
        dual = "Yes (`lyric_encoder_lora` + `decoder`)" if info["has_lyric_encoder_lora"] else "No (`decoder`)"
        p = info["recommended_params"]
        rows.append(
            f"| `{name}` | `{info['role']}` | `{info['base_model']}` | {dual} | {mb} MB | "
            f"`steps={p['steps']}, cfg={p['guidance_scale']}, scale={p['decoder_scale']}` |"
        )
    table = "\n".join(rows)
    return f"""---
license: {LICENSE_ID}
base_model:
  - ACE-Step/Ace-Step1.5
language:
  - fi
  - en
  - de
  - it
  - es
tags:
  - audio
  - music
  - ace-step
  - lora
  - peft
  - finnish
  - singing
  - super-instrument
---

# Super Studio LoRAs (`super-studio-loras`)

Production PEFT LoRA pack for **Super Studio** (ACE-Step 1.5 XL & Turbo Super-Instrument pipeline), featuring the **Stage 5 Finnish Vocal Dual-LoRA** (`model.encoder.lyric_encoder` + `model.decoder`) alongside clean solo instrument adapters.

## Included Adapters

| Adapter | Role | Base Model | Dual-LoRA | Size | Recommended Inference Defaults |
|---|---|---|---|---|---|
{table}

### Stage 5 Finnish Vocal Highlights (`stage5_fi_vocal_xl`)
- **Dual-LoRA architecture:** Jointly adapts `model.encoder.lyric_encoder` (`embed_tokens` + attention + MLP, 24 MB) and `model.decoder` (121 MB) so native Finnish grapheme-to-phoneme mapping (`ä/ö/y`, vowel/consonant length, crisp sibilants) is learned directly inside the lyric encoder.
- **Zero 16 kHz audio:** Trained strictly on high-bandwidth 22–48 kHz multi-speaker Finnish speech + 48 kHz studio singing.
- **Measured intelligibility:** Finnish singing Whisper CER on the *Musta Joulu* stress test dropped from **70.9% (epoch 0) → 2.53% (epoch 16)** (mean Finnish singing CER **62.8% → 4.43%**).
- **Important inference tip:** Use **`[Chorus]`** (rather than `[Verse]`) as the section header for sung Finnish phrases (`decoder_scale=0.82`, `lyric_lora_scale=1.0`, `steps=32`, `guidance_scale=2.6`, `use_adg=True`, `shift=3.0`). Use `[Spoken Word]` with `decoder_scale=0.70`, `guidance_scale=2.4` for spoken passages.

## Quick Usage with `super-studio`

```python
from engine.registry import resolve_adapter
from engine.lora_utils import load_super_lora

# Auto-resolves locally (`~/super-studio-loras`) or downloads lazily from Hugging Face Hub:
voc = resolve_adapter("hf:{DEFAULT_HF_REPO}:stage5_fi_vocal_xl")
inst = resolve_adapter("hf:{DEFAULT_HF_REPO}:stage2_turbo_super")

# Load both decoder + companion lyric_encoder_lora onto an AceStepHandler (`dit`):
load_super_lora(
    dit,
    voc.path,
    decoder_scale=voc.spec.recommended_params["decoder_scale"],
    lyric_scale=voc.spec.recommended_params["lyric_lora_scale"],
)
```

Or configure an environment variable so bare names (`"stage5_fi_vocal_xl"`) resolve automatically:
```bash
export SUPER_STUDIO_HF_REPO="{DEFAULT_HF_REPO}"
# or for fully offline local usage:
export SUPER_STUDIO_LORA_DIR="$HOME/super-studio-loras"
```

## License & Dataset Attribution

Released under **CC-BY-NC-SA 4.0** (`{LICENSE_ID}`) to respect the non-commercial ShareAlike terms of upstream studio singing and orchestral training datasets:

- **Base model:** ACE-Step 1.5 (`Apache-2.0`)
- **Finnish Speech (22–48 kHz):** Mozilla Common Voice 22.0 (`CC0`), EuroSpeech-24kHz (`CC-BY-4.0`), CSS10 Finnish (`CC0`)
- **Singing (48 kHz):** GTSinger (`CC-BY-NC-SA-4.0`)
- **Solo Instruments:** URMP (`CC-BY-NC`), GuitarSet (`CC-BY-4.0`), Slakh2100 (`CC-BY-4.0`)
"""


def build_pack(src_dir: Path, out_dir: Path, adapters: list[str]) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    registry: dict[str, Any] = {
        "schema_version": "super-studio-loras-v1",
        "license": LICENSE_ID,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "adapters": {},
    }

    for name in adapters:
        if name not in PACK_CATALOG:
            raise ValueError(f"Unknown adapter `{name}` (known: {', '.join(PACK_CATALOG)})")
        spec = PACK_CATALOG[name]
        src_ad = src_dir / name
        if not (src_ad / "adapter_config.json").is_file():
            raise FileNotFoundError(f"Source adapter missing: {src_ad}")

        dst_ad = out_dir / name
        if dst_ad.exists():
            shutil.rmtree(dst_ad)
        dst_ad.mkdir(parents=True, exist_ok=True)

        file_entries: dict[str, dict[str, Any]] = {}
        total_bytes = 0
        for rel in spec["files"]:
            s_file = src_ad / rel
            if not s_file.is_file():
                if rel.endswith("summary.json"):
                    continue
                raise FileNotFoundError(f"Required adapter file missing: {s_file}")
            d_file = dst_ad / rel
            d_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s_file, d_file)
            size = d_file.stat().st_size
            total_bytes += size
            file_entries[rel] = {"bytes": size, "sha256": sha256_file(d_file)}

        registry["adapters"][name] = {
            "role": spec["role"],
            "base_model": spec["base_model"],
            "languages": spec["languages"],
            "has_lyric_encoder_lora": spec["has_lyric_encoder_lora"],
            "license": LICENSE_ID,
            "description": spec["description"],
            "recommended_params": spec["recommended_params"],
            "total_bytes": total_bytes,
            "files": file_entries,
        }
        print(f"[pack] {name:20s} -> {dst_ad} ({total_bytes / (1024*1024):.1f} MB, {len(file_entries)} files)", flush=True)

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
        "*.safetensors filter=lfs diff=lfs merge=lfs -text\n",
        encoding="utf-8",
    )
    print(f"[pack] Wrote registry.json + README.md + LICENSE (license={LICENSE_ID}) in {out_dir}", flush=True)
    return registry


def upload_pack(out_dir: Path, repo_id: str, *, private: bool = False) -> str:
    from huggingface_hub import HfApi

    api = HfApi()
    api.create_repo(repo_id=repo_id, repo_type="model", private=private, exist_ok=True)
    url = api.upload_folder(
        folder_path=str(out_dir),
        repo_id=repo_id,
        repo_type="model",
        commit_message="Upload Super Studio LoRA pack (Stage 5 Finnish Dual-LoRA + Stage 2 instruments)",
    )
    print(f"[upload] Published to https://huggingface.co/{repo_id} ({url})", flush=True)
    return str(url)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Package and optionally upload Super Studio LoRAs to Hugging Face Hub")
    ap.add_argument("--src", type=Path, default=Path.home() / "daw" / "loras", help="Source directory containing trained LoRAs")
    ap.add_argument("--out", type=Path, default=Path.home() / "super-studio-loras", help="Output Model Pack directory")
    ap.add_argument(
        "--adapters",
        nargs="+",
        default=list(PACK_CATALOG.keys()),
        help="Adapter names to include (default: stage5_fi_vocal_xl stage2_turbo_super stage2_xl_super)",
    )
    ap.add_argument("--skip-build", action="store_true", help="Skip copying/hashing and only upload existing --out")
    ap.add_argument("--upload", type=str, default="", help="Hugging Face repo ID to upload to (e.g. user/super-studio-loras)")
    ap.add_argument("--private", action="store_true", help="Create Hugging Face repo as private when uploading")
    args = ap.parse_args(argv)

    if not args.skip_build:
        build_pack(args.src.expanduser(), args.out.expanduser(), args.adapters)
    if args.upload:
        upload_pack(args.out.expanduser(), args.upload.strip(), private=args.private)
    return 0


if __name__ == "__main__":
    sys.exit(main())
