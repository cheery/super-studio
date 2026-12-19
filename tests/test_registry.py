"""Offline tests for `engine/registry.py` (local pack resolution, registry.json params, mocked HF download)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.registry import (
    DEFAULT_HF_REPO,
    list_available_adapters,
    load_registry,
    parse_hf_ref,
    resolve_adapter,
)


def _make_fake_pack(pack_dir: Path) -> None:
    s5 = pack_dir / "stage5_fi_vocal_xl"
    (s5 / "lyric_encoder_lora").mkdir(parents=True)
    (s5 / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "acestep-v15-xl-base"}), encoding="utf-8")
    (s5 / "lyric_encoder_lora" / "adapter_config.json").write_text(json.dumps({"peft_type": "LORA"}), encoding="utf-8")

    turbo = pack_dir / "stage2_turbo_super"
    turbo.mkdir(parents=True)
    (turbo / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "acestep-v15-turbo"}), encoding="utf-8")

    registry = {
        "schema_version": "super-studio-loras-v1",
        "license": "cc-by-nc-sa-4.0",
        "adapters": {
            "stage5_fi_vocal_xl": {
                "role": "vocal",
                "base_model": "acestep-v15-xl-base",
                "languages": ["fi", "en"],
                "has_lyric_encoder_lora": True,
                "license": "cc-by-nc-sa-4.0",
                "recommended_params": {"steps": 32, "guidance_scale": 2.6, "decoder_scale": 0.82, "lyric_lora_scale": 1.0, "default_tag": "[Chorus]"},
            },
            "stage2_turbo_super": {
                "role": "instrument",
                "base_model": "acestep-v15-turbo",
                "languages": [],
                "has_lyric_encoder_lora": False,
                "license": "cc-by-nc-sa-4.0",
                "recommended_params": {"steps": 8, "guidance_scale": 1.0, "decoder_scale": 1.0},
            },
        },
    }
    (pack_dir / "registry.json").write_text(json.dumps(registry), encoding="utf-8")


def test_parse_hf_ref_validation() -> None:
    assert parse_hf_ref("stage5_fi_vocal_xl") is None
    assert parse_hf_ref("hf:henri/super-studio-loras:stage5_fi_vocal_xl") == (
        "henri/super-studio-loras",
        "stage5_fi_vocal_xl",
    )
    with pytest.raises(ValueError):
        parse_hf_ref("hf:missing_colon")


def test_local_pack_discovery_and_resolution(tmp_path: Path) -> None:
    pack = tmp_path / "super-studio-loras"
    _make_fake_pack(pack)

    reg = load_registry(pack)
    assert set(reg.keys()) == {"stage5_fi_vocal_xl", "stage2_turbo_super"}
    assert reg["stage5_fi_vocal_xl"].license == "cc-by-nc-sa-4.0"

    avail = list_available_adapters([pack])
    assert avail["stage5_fi_vocal_xl"].has_lyric_encoder_lora is True
    assert avail["stage2_turbo_super"].has_lyric_encoder_lora is False

    res = resolve_adapter("stage5_fi_vocal_xl", search_roots=[pack], allow_download=False)
    assert res.source == "local"
    assert res.spec.recommended_params["default_tag"] == "[Chorus]"
    assert res.spec.recommended_params["steps"] == 32


def test_hf_resolution_uses_snapshot_download_when_not_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remote_pack = tmp_path / "hf_cache_pack"
    _make_fake_pack(remote_pack)
    calls: list[dict] = []

    def fake_snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(remote_pack)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=fake_snapshot_download))
    empty_local = tmp_path / "empty_local"
    empty_local.mkdir()

    res = resolve_adapter(
        "hf:henrituhola/super-studio-loras:stage5_fi_vocal_xl",
        search_roots=[empty_local],
        allow_download=True,
    )
    assert res.source == "huggingface"
    assert res.has_lyric_encoder_lora is True
    assert calls and calls[0]["repo_id"] == "henrituhola/super-studio-loras"
    assert "stage5_fi_vocal_xl/*" in calls[0]["allow_patterns"]

    # Bare adapter name falls back to DEFAULT_HF_REPO when not present locally
    monkeypatch.delenv("SUPER_STUDIO_HF_REPO", raising=False)
    calls.clear()
    res_default = resolve_adapter("stage2_turbo_super", search_roots=[empty_local], allow_download=True)
    assert res_default.source == "huggingface"
    assert calls and calls[0]["repo_id"] == DEFAULT_HF_REPO
