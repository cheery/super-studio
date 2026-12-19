"""Zero-config local + Hugging Face LoRA adapter registry & resolver for Super Studio.

Resolution order for `resolve_adapter(ref)`:
  1. Explicit local directory path containing `adapter_config.json`
  2. Named adapter inside local search roots:
       - `$SUPER_STUDIO_LORA_DIR/<name>`
       - `<repo_root>/loras/<name>`
       - `~/super-studio-loras/<name>`
       - `~/daw/loras/<name>`
  3. Hugging Face Hub model pack (`hf:<repo_id>:<adapter_name>`, or `<adapter_name>` with
     `$SUPER_STUDIO_HF_REPO` / explicit `hf_repo`), downloaded lazily via `snapshot_download`
     with `allow_patterns=[f"{adapter_name}/*", "registry.json"]`.

Every resolved `ResolvedAdapter` carries validated default parameters from `registry.json`
(when present), keeping model-specific settings (`[Chorus]`, 32 steps, decoder/lyric scales)
co-located with the weights rather than hardcoded in the UI.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lora_utils import has_lyric_encoder_lora

DEFAULT_HF_REPO = "henrituhola/super-studio-loras"


@dataclass(frozen=True)
class AdapterSpec:
    """Declarative metadata for a Super-Instrument LoRA adapter."""

    name: str
    role: str  # "vocal" | "instrument"
    base_model: str
    languages: tuple[str, ...] = ()
    has_lyric_encoder_lora: bool = False
    recommended_params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    license: str = "cc-by-nc-sa-4.0"

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> "AdapterSpec":
        return cls(
            name=name,
            role=str(data.get("role", "instrument")),
            base_model=str(data.get("base_model", "acestep-v15-xl-base")),
            languages=tuple(str(x) for x in (data.get("languages") or ())),
            has_lyric_encoder_lora=bool(data.get("has_lyric_encoder_lora", False)),
            recommended_params=dict(data.get("recommended_params") or {}),
            description=str(data.get("description", "")),
            license=str(data.get("license", "cc-by-nc-sa-4.0")),
        )


@dataclass(frozen=True)
class ResolvedAdapter:
    """Resolved local path to an adapter directory plus its registry spec."""

    name: str
    path: Path
    source: str  # "local" | "huggingface"
    spec: AdapterSpec
    has_lyric_encoder_lora: bool


def default_local_search_roots(repo_root: Path | None = None) -> list[Path]:
    """Return ordered local directories searched for packaged LoRA packs."""
    roots: list[Path] = []
    env_dir = os.environ.get("SUPER_STUDIO_LORA_DIR", "").strip()
    if env_dir:
        roots.append(Path(env_dir).expanduser())
    if repo_root is not None:
        roots.append(Path(repo_root) / "loras")
    else:
        roots.append(Path(__file__).resolve().parent.parent / "loras")
    roots.append(Path.home() / "super-studio-loras")
    roots.append(Path.home() / "daw" / "loras")
    # Deduplicate preserving order
    seen: set[Path] = set()
    uniq: list[Path] = []
    for r in roots:
        rp = r.resolve() if r.exists() else r
        if rp not in seen:
            seen.add(rp)
            uniq.append(r)
    return uniq


def load_registry(pack_dir: Path | str) -> dict[str, AdapterSpec]:
    """Load `registry.json` from a local model-pack directory if present."""
    reg_p = Path(pack_dir) / "registry.json"
    if not reg_p.is_file():
        return {}
    raw = json.loads(reg_p.read_text(encoding="utf-8"))
    adapters = raw.get("adapters") or {}
    return {name: AdapterSpec.from_dict(name, cfg) for name, cfg in adapters.items() if isinstance(cfg, dict)}


def _infer_base_model(adapter_dir: Path) -> str:
    cfg_p = adapter_dir / "adapter_config.json"
    if not cfg_p.is_file():
        return "acestep-v15-xl-base"
    try:
        meta = json.loads(cfg_p.read_text(encoding="utf-8"))
        base = str(meta.get("base_model_name_or_path") or "").lower()
        for variant in (
            "acestep-v15-xl-base",
            "acestep-v15-xl-sft",
            "acestep-v15-xl-turbo",
            "acestep-v15-base",
            "acestep-v15-sft",
            "acestep-v15-turbo",
        ):
            if variant in base:
                return variant
    except Exception:
        pass
    return "acestep-v15-xl-base"


def _spec_for_dir(name: str, adapter_dir: Path) -> AdapterSpec:
    parent_reg = load_registry(adapter_dir.parent)
    if name in parent_reg:
        return parent_reg[name]
    has_lyric = has_lyric_encoder_lora(adapter_dir)
    base_model = _infer_base_model(adapter_dir)
    is_turbo = "turbo" in base_model
    is_vocal = has_lyric or "vocal" in name.lower() or "_fi_" in name.lower()
    rec_params: dict[str, Any] = (
        {"steps": 8, "guidance_scale": 1.0, "decoder_scale": 1.0, "use_adg": False, "shift": 3.0}
        if is_turbo
        else (
            {
                "steps": 32,
                "guidance_scale": 2.6,
                "decoder_scale": 0.82,
                "lyric_lora_scale": 1.0,
                "default_tag": "[Chorus]",
                "use_adg": True,
                "shift": 3.0,
            }
            if is_vocal
            else {"steps": 24, "guidance_scale": 2.0, "decoder_scale": 1.0, "use_adg": True, "shift": 3.0}
        )
    )
    return AdapterSpec(
        name=name,
        role="vocal" if is_vocal else "instrument",
        base_model=base_model,
        languages=("fi", "en", "de", "it", "es") if is_vocal else (),
        has_lyric_encoder_lora=has_lyric,
        recommended_params=rec_params,
    )


def parse_hf_ref(ref: str) -> tuple[str, str] | None:
    """Parse `hf:<owner>/<repo>:<adapter_name>` into `(repo_id, adapter_name)`."""
    if not ref.startswith("hf:"):
        return None
    rest = ref[3:].strip()
    if ":" not in rest:
        raise ValueError(f"Expected `hf:<owner>/<repo>:<adapter_name>`, got {ref!r}")
    repo_id, adapter_name = rest.rsplit(":", 1)
    repo_id, adapter_name = repo_id.strip(), adapter_name.strip().strip("/")
    if not repo_id or not adapter_name:
        raise ValueError(f"Invalid Hugging Face adapter reference: {ref!r}")
    return repo_id, adapter_name


def list_available_adapters(search_roots: list[Path] | None = None) -> dict[str, ResolvedAdapter]:
    """Discover all locally available LoRA adapters across configured search roots."""
    roots = search_roots if search_roots is not None else default_local_search_roots()
    found: dict[str, ResolvedAdapter] = {}
    for root in roots:
        if not root.is_dir():
            continue
        reg = load_registry(root)
        # Prefer adapters explicitly listed in registry.json first
        names = list(reg.keys()) + sorted(p.name for p in root.iterdir() if p.is_dir() and p.name not in reg)
        for name in names:
            if name in found:
                continue
            cand = root / name
            if (cand / "adapter_config.json").is_file():
                spec = reg.get(name) or _spec_for_dir(name, cand)
                found[name] = ResolvedAdapter(
                    name=name,
                    path=cand.resolve(),
                    source="local",
                    spec=spec,
                    has_lyric_encoder_lora=has_lyric_encoder_lora(cand),
                )
    return found


def resolve_adapter(
    ref: str | Path,
    *,
    search_roots: list[Path] | None = None,
    hf_repo: str | None = None,
    allow_download: bool = True,
) -> ResolvedAdapter:
    """Resolve a local path, adapter name, or `hf:<repo_id>:<name>` into a local `ResolvedAdapter`."""
    ref_str = str(ref).strip()
    if not ref_str:
        raise ValueError("Empty adapter reference")

    # 1. Explicit `hf:<repo_id>:<name>` reference
    hf_parsed = parse_hf_ref(ref_str)
    if hf_parsed is not None:
        repo_id, adapter_name = hf_parsed
        # Check local roots first so offline work stays instant when already packaged locally!
        roots = search_roots if search_roots is not None else default_local_search_roots()
        for root in roots:
            cand = root / adapter_name
            if (cand / "adapter_config.json").is_file():
                return ResolvedAdapter(
                    name=adapter_name,
                    path=cand.resolve(),
                    source="local",
                    spec=_spec_for_dir(adapter_name, cand),
                    has_lyric_encoder_lora=has_lyric_encoder_lora(cand),
                )
        if not allow_download:
            raise FileNotFoundError(f"Adapter `{adapter_name}` not found locally and allow_download=False")
        return _download_from_hf(repo_id, adapter_name)

    # 2. Direct filesystem path
    direct = Path(ref_str).expanduser()
    if (direct / "adapter_config.json").is_file():
        return ResolvedAdapter(
            name=direct.name,
            path=direct.resolve(),
            source="local",
            spec=_spec_for_dir(direct.name, direct),
            has_lyric_encoder_lora=has_lyric_encoder_lora(direct),
        )

    # 3. Search local roots by adapter name
    roots = search_roots if search_roots is not None else default_local_search_roots()
    for root in roots:
        cand = root / ref_str
        if (cand / "adapter_config.json").is_file():
            return ResolvedAdapter(
                name=ref_str,
                path=cand.resolve(),
                source="local",
                spec=_spec_for_dir(ref_str, cand),
                has_lyric_encoder_lora=has_lyric_encoder_lora(cand),
            )

    # 4. Fallback to configured Hugging Face model pack repo (defaults to DEFAULT_HF_REPO)
    fallback_repo = (
        hf_repo if hf_repo is not None else os.environ.get("SUPER_STUDIO_HF_REPO", DEFAULT_HF_REPO)
    ).strip()
    if fallback_repo and allow_download:
        return _download_from_hf(fallback_repo, ref_str)

    searched = ", ".join(str(r) for r in roots)
    raise FileNotFoundError(
        f"Could not resolve LoRA adapter `{ref_str}` (searched: {searched}; "
        "set SUPER_STUDIO_LORA_DIR or SUPER_STUDIO_HF_REPO, or pass `hf:<owner>/<repo>:<name>`)."
    )


def _download_from_hf(repo_id: str, adapter_name: str) -> ResolvedAdapter:
    from huggingface_hub import snapshot_download

    local_root = Path(
        snapshot_download(
            repo_id=repo_id,
            repo_type="model",
            allow_patterns=[f"{adapter_name}/*", "registry.json"],
        )
    )
    cand = local_root / adapter_name
    if not (cand / "adapter_config.json").is_file():
        raise FileNotFoundError(f"Adapter `{adapter_name}` not found inside Hugging Face repo `{repo_id}`")
    return ResolvedAdapter(
        name=adapter_name,
        path=cand.resolve(),
        source="huggingface",
        spec=_spec_for_dir(adapter_name, cand),
        has_lyric_encoder_lora=has_lyric_encoder_lora(cand),
    )
