#!/usr/bin/env python3
"""Standalone Modal.com Stage 5 Dual-LoRA (`lyric_encoder_lora` + `decoder`) trainer for Super Studio.

Cleanly extracted from `~/daw` v1 (reproduced 2.53% Finnish singing Whisper CER on Musta Joulu
stress test, down from 70.9% at epoch 0). Serves both to reproduce/refine Stage 5 Dual-LoRA
and as the reference Modal GPU harness for Month-2 lightweight SVS/SVC trainers.

Usage:
  1. Ensure data & checkpoints exist on Modal Volume `daw-instrument-vol`:
       modal run engine/training/modal_collectors.py --dataset all
  2. Preprocess vocal tensors for live `lyric_encoder` gradients:
       modal run engine/training/modal_stage5_xl.py --stage preprocess
  3. Train joint `lyric_encoder` + `decoder` LoRA on H100 (~54 min for 16 epochs):
       modal run engine/training/modal_stage5_xl.py --stage train --epochs 16
  4. Download trained Dual-LoRA locally:
       modal volume get daw-instrument-vol runs/stage5_fi_vocal_xl/best/adapter ./loras/stage5_fi_vocal_xl
"""
from __future__ import annotations

import json
import math
import random
import shutil
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-stage5-xl"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
ACESTEP_ROOT = "/opt/ACE-Step-1.5"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

train_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg", "libsndfile1", "curl")
    .pip_install(
        "torch==2.6.0",
        "torchaudio==2.6.0",
        "numpy>=1.26,<2.3",
        "soundfile",
        "scipy",
        "peft>=0.14.0",
        "transformers>=4.51.0,<5.0.0",
        "diffusers>=0.32.0",
        "accelerate>=1.0.0",
        "huggingface_hub>=0.27.0",
        "einops",
        "loguru",
        "PyWavelets",
        "vector-quantize-pytorch",
        "pydantic",
        "pyyaml",
        "pyarrow",
        "tqdm",
    )
    .run_commands(
        f"git clone --depth 1 https://github.com/ace-step/ACE-Step-1.5.git {ACESTEP_ROOT}",
        f"pip install --no-deps -e {ACESTEP_ROOT}",
    )
    .env({"PYTHONPATH": f"/app:{ACESTEP_ROOT}", "HF_HOME": f"{VOL_MOUNT}/hf_cache"})
    .add_local_dir("engine", remote_path="/app/engine")
)


def _link_checkpoints() -> None:
    ckpt_link = Path(ACESTEP_ROOT) / "checkpoints"
    if ckpt_link.exists() or ckpt_link.is_symlink():
        if ckpt_link.is_symlink():
            ckpt_link.unlink()
        else:
            shutil.rmtree(ckpt_link)
    ckpt_link.symlink_to(Path(VOL_MOUNT) / "checkpoints")


def _pack_sequences_live(hidden1: Any, hidden2: Any, mask1: Any, mask2: Any) -> tuple[Any, Any]:
    """Differentiable replica of ACE-Step `pack_sequences` for live `lyric_encoder` gradients."""
    import torch

    hidden_cat = torch.cat([hidden1, hidden2], dim=1)
    mask_cat = torch.cat([mask1, mask2], dim=1)
    B, L, D = hidden_cat.shape
    sort_idx = mask_cat.argsort(dim=1, descending=True, stable=True)
    hidden_left = torch.gather(hidden_cat, 1, sort_idx.unsqueeze(-1).expand(B, L, D))
    lengths = mask_cat.sum(dim=1)
    new_mask = torch.arange(L, dtype=torch.long, device=hidden_cat.device).unsqueeze(0) < lengths.unsqueeze(1)
    return hidden_left, new_mask


def _build_eval_melody() -> list[Any]:
    from engine.guide_synth import GuideNote

    raw = [
        (0.0, 1.0, 69), (1.0, 1.5, 72), (1.5, 2.0, 76), (2.0, 3.0, 74), (3.0, 4.0, 72),
        (4.0, 5.0, 71), (5.0, 6.0, 69), (6.0, 7.8, 64), (8.0, 9.0, 65), (9.0, 10.0, 69),
        (10.0, 11.0, 72), (11.0, 12.0, 71), (12.0, 13.0, 69), (13.0, 14.0, 67), (14.0, 15.8, 69),
    ]
    return [GuideNote(s0, s1, p, 0.85) for s0, s1, p in raw]


def _build_musta_joulu_eval_guide() -> list[Any]:
    from engine.guide_synth import GuideNote

    raw = [
        (0.20, 0.90, 60), (0.90, 1.55, 63), (1.55, 2.20, 62), (2.20, 3.00, 60),
        (3.40, 4.10, 60), (4.10, 4.85, 63), (4.85, 5.65, 62), (5.65, 6.60, 58),
        (7.00, 7.75, 60), (7.75, 8.50, 63), (8.50, 9.25, 62), (9.25, 10.00, 59),
        (10.40, 11.20, 60), (11.20, 12.00, 62), (12.00, 12.80, 63), (12.80, 13.60, 60),
    ]
    return [GuideNote(s0, s1, p, 0.86) for s0, s1, p in raw]


def _build_spoken_eval_guide() -> list[Any]:
    from engine.guide_synth import GuideNote

    raw = [(0.30, 1.80, 50), (1.80, 3.20, 48), (3.60, 5.40, 51), (5.40, 6.80, 48), (7.20, 9.40, 47)]
    return [GuideNote(s0, s1, p, 0.78) for s0, s1, p in raw]


@app.function(image=train_image, volumes={VOL_MOUNT: vol}, gpu="A100-40GB", memory=49152, timeout=7200)
def preprocess_stage5(
    run_name: str = "stage5_fi_vocal_xl",
    config_path: str = "acestep-v15-xl-base",
    max_fi_train_pairs: int = 6800,
    max_gtsinger_per_singer: int = 240,
    shard_size: int = 1000,
    seed: int = 105,
) -> dict[str, Any]:
    """Precompute frozen Stage 5 inputs (`target/context_latents`, `lyric_embeds`, `text_proj`, `timbre_embs`)."""
    import torch
    from acestep.handler import AceStepHandler
    from acestep.training.dataset_builder_modules.preprocess_context import build_context_latents

    from engine.training.dataset import (
        discover_gtsinger_pairs,
        discover_stage5_finnish_vocal_pairs,
        render_pair_audio,
        save_pairs_jsonl,
    )

    fi_root = Path(VOL_MOUNT) / "finnish_vocal_hq"
    gts_root = Path(VOL_MOUNT) / "gtsinger"
    out_root = Path(VOL_MOUNT) / "tensors" / run_name
    out_root.mkdir(parents=True, exist_ok=True)

    fi_train, fi_val = discover_stage5_finnish_vocal_pairs(
        fi_root,
        max_train_pairs=max_fi_train_pairs,
        legato_notes_fraction=0.65,
        legato_f0_fraction=0.20,
        f0_notes_fraction=0.15,
        neutral_vocal_tag_fraction=0.50,
        seed=seed,
    )
    if not fi_train:
        raise RuntimeError(f"No Finnish vocal pairs found in {fi_root}. Run modal_collectors.py --dataset finnish_hq first.")
    gts_train, gts_val = discover_gtsinger_pairs(gts_root, max_pairs_per_singer=max_gtsinger_per_singer, seed=seed + 1)

    tr_all = fi_train + gts_train
    va_all = fi_val + gts_val
    save_pairs_jsonl(tr_all, out_root / "pairs_train.jsonl")
    save_pairs_jsonl(va_all, out_root / "pairs_val.jsonl")

    _link_checkpoints()
    dit = AceStepHandler()
    msg, ok = dit.initialize_service(project_root=ACESTEP_ROOT, config_path=config_path, device="cuda", use_flash_attention=False, compile_model=False)
    if not ok:
        raise RuntimeError(f"ACE-Step init failed: {msg}")

    device, dtype, model, vae = dit.device, dit.dtype, dit.model, dit.vae
    text_encoder, text_tokenizer = dit.text_encoder, dit.text_tokenizer
    silence_latent = dit.silence_latent.to(device=device, dtype=dtype)
    text_dev = next(text_encoder.parameters()).device

    def _vae_enc(arr_f32: Any) -> torch.Tensor:
        wav = torch.from_numpy(arr_f32.T).unsqueeze(0).to(device=device, dtype=vae.dtype)
        with torch.no_grad():
            lat = dit.tiled_encode(wav, offload_latent_to_cpu=False)
        if lat.shape[1] == 64 and lat.shape[2] != 64:
            lat = lat.transpose(1, 2)
        return lat.to(device=device, dtype=dtype)

    def _encode_one(pair: Any) -> dict[str, Any] | None:
        try:
            target_arr, guide_arr, ref_arr = render_pair_audio(pair, sample_rate=48000)
        except Exception:
            return None
        if len(target_arr) < 48000:
            return None
        dur_sec = max(1.0, len(target_arr) / 48000.0)
        ref_lat = _vae_enc(ref_arr) if (ref_arr is not None and len(ref_arr) >= 48000) else torch.zeros((1, 1, 64), device=device, dtype=dtype)
        ref_order = torch.zeros(1, device=device, dtype=torch.long)

        text_prompt = f"# Instruction\n{pair.instruction}\n\n# Caption\n{pair.caption}\n\n# Metas\n- duration: {int(round(dur_sec))} seconds\n<|endoftext|>"
        lyrics_text = f"# Languages\n{pair.vocal_language}\n\n# Lyric\n{pair.lyrics}<|endoftext|>"
        t_ids = text_tokenizer(text_prompt, padding="longest", truncation=True, max_length=256, return_tensors="pt").input_ids.to(text_dev)
        l_ids = text_tokenizer(lyrics_text, padding="longest", truncation=True, max_length=512, return_tensors="pt").input_ids.to(text_dev)

        with torch.no_grad():
            text_proj = model.encoder.text_projector(text_encoder(t_ids).last_hidden_state.to(device=device, dtype=dtype))
            lyric_emb = text_encoder.embed_tokens(l_ids).to(device=device, dtype=dtype)
            timbre_embs, timbre_mask = model.encoder.timbre_encoder(ref_lat, ref_order)
            valid_r = timbre_mask[0].bool()
            timbre_trim = timbre_embs[0][valid_r] if valid_r.any() else timbre_embs[0, :1]
            t_lat, g_lat = _vae_enc(target_arr), _vae_enc(guide_arr)
            T = min(t_lat.shape[1], g_lat.shape[1])
            if T < 10:
                return None
            t_lat, g_lat = t_lat[:, :T, :], g_lat[:, :T, :]
            ctx_lat = build_context_latents(silence_latent, T, device, dtype, src_latents=g_lat)

        return {
            "pair_id": pair.pair_id,
            "instrument_code": pair.instrument_code,
            "modality": pair.modality,
            "target_latents": t_lat.squeeze(0).to(torch.bfloat16).cpu(),
            "context_latents": ctx_lat.squeeze(0).to(torch.bfloat16).cpu(),
            "lyric_embeds": lyric_emb.squeeze(0).to(torch.bfloat16).cpu(),
            "text_proj": text_proj.squeeze(0).to(torch.bfloat16).cpu(),
            "timbre_embs": timbre_trim.to(torch.bfloat16).cpu(),
        }

    train_shards: list[str] = []
    n_train_ok = 0
    for s_idx, start in enumerate(range(0, len(tr_all), shard_size)):
        shard_p = out_root / f"train_shard_{s_idx:03d}.pt"
        if shard_p.is_file():
            existing = torch.load(shard_p, map_location="cpu", weights_only=False)
            n_train_ok += len(existing)
            train_shards.append(str(shard_p))
            continue
        items = [rec for pair in tr_all[start : start + shard_size] if (rec := _encode_one(pair)) is not None]
        torch.save(items, shard_p)
        vol.commit()
        n_train_ok += len(items)
        train_shards.append(str(shard_p))

    val_shard_p = out_root / "val_shard.pt"
    if val_shard_p.is_file():
        val_items = torch.load(val_shard_p, map_location="cpu", weights_only=False)
    else:
        val_items = [rec for pair in va_all if (rec := _encode_one(pair)) is not None]
        torch.save(val_items, val_shard_p)
        vol.commit()

    manifest = {
        "run_name": run_name,
        "config_path": config_path,
        "train_shards": train_shards,
        "val_shard": str(val_shard_p),
        "train_count": n_train_ok,
        "val_count": len(val_items),
    }
    (out_root / "stage5_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    vol.commit()
    return manifest


@app.function(image=train_image, volumes={VOL_MOUNT: vol}, gpu="H100", memory=65536, timeout=10800)
def train_stage5(
    run_name: str = "stage5_fi_vocal_xl",
    config_path: str = "acestep-v15-xl-base",
    epochs: int = 16,
    lyric_lr: float = 1.5e-4,
    decoder_lr: float = 5.0e-5,
    lyric_rank: int = 32,
    lyric_alpha: int = 64,
    decoder_rank: int = 48,
    decoder_alpha: int = 96,
    batch_size: int = 8,
    grad_accum: int = 2,
    cfg_dropout: float = 0.15,
    fi_ratio: float = 0.68,
    epoch_samples: int = 4800,
    eval_every: int = 4,
    seed: int = 105,
    init_decoder_adapter: str = "/vol/runs/stage2_xl_super/final/adapter",
) -> dict[str, Any]:
    """Jointly train `model.encoder.lyric_encoder` LoRA + `model.decoder` LoRA on H100 with Whisper Finnish CER eval."""
    import numpy as np
    import soundfile as sf
    import torch
    from acestep.handler import AceStepHandler
    from acestep.inference import GenerationConfig, GenerationParams, generate_music
    from peft import LoraConfig, PeftModel, get_peft_model

    from engine import (
        LYRIC_ENCODER_LORA_SUBDIR,
        SUPER_INSTRUMENT_INSTRUCTION,
        compute_finnish_cer,
        measure_pitch_fidelity,
        render_notes_to_guide,
    )
    from engine.audio_io import read_audio_file, write_audio_file
    from engine.training.dataset import build_stage5_vocal_epoch_indices, load_pairs_jsonl

    torch.manual_seed(seed)
    random.seed(seed)

    tensor_root = Path(VOL_MOUNT) / "tensors" / run_name
    manifest = json.loads((tensor_root / "stage5_manifest.json").read_text(encoding="utf-8"))
    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    eval_dir = run_dir / "eval_audio"
    eval_dir.mkdir(parents=True, exist_ok=True)

    _link_checkpoints()
    dit = AceStepHandler()
    msg, ok = dit.initialize_service(project_root=ACESTEP_ROOT, config_path=config_path, device="cuda", use_flash_attention=False, compile_model=False)
    if not ok:
        raise RuntimeError(f"ACE-Step init failed: {msg}")

    train_data: list[dict[str, Any]] = []
    for sp in manifest["train_shards"]:
        train_data.extend(torch.load(sp, map_location="cpu", weights_only=False))
    val_data: list[dict[str, Any]] = torch.load(manifest["val_shard"], map_location="cpu", weights_only=False)
    train_inst_codes = [str(s.get("instrument_code", "voc_fi")) for s in train_data]

    en_ref_wav: str | None = None
    if (tensor_root / "pairs_val.jsonl").is_file():
        en_match = next(
            (p for p in load_pairs_jsonl(tensor_root / "pairs_val.jsonl") if p.instrument_code == "voc_en" and p.ref_audio_path and Path(p.ref_audio_path).is_file()),
            None,
        )
        if en_match is not None and en_match.ref_audio_path:
            arr, sr = read_audio_file(en_match.ref_audio_path, target_sr=48000)
            en_ref_p = eval_dir / "ref_voc_en.wav"
            sf.write(en_ref_p, arr[int(en_match.ref_start_sec * sr) : int(en_match.ref_end_sec * sr)], 48000, subtype="PCM_24")
            en_ref_wav = str(en_ref_p)

    model, device, dtype = dit.model, dit.device, dit.dtype
    model.requires_grad_(False)
    model.encoder.lyric_encoder = get_peft_model(
        model.encoder.lyric_encoder,
        LoraConfig(
            r=lyric_rank,
            lora_alpha=lyric_alpha,
            lora_dropout=0.05,
            target_modules=["embed_tokens", "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
            bias="none",
        ),
    ).to(device=device, dtype=dtype)

    if init_decoder_adapter and Path(init_decoder_adapter).is_dir():
        model.decoder = PeftModel.from_pretrained(model.decoder, init_decoder_adapter, is_trainable=True).to(device=device, dtype=dtype)
    else:
        model.decoder = get_peft_model(
            model.decoder,
            LoraConfig(r=decoder_rank, lora_alpha=decoder_alpha, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], bias="none"),
        ).to(device=device, dtype=dtype)
    null_emb = model.null_condition_emb.to(device=device, dtype=dtype)

    whisper_holder: dict[str, Any] = {"pipe": None}

    def _transcribe_fi(wav_p: Path) -> str:
        try:
            from transformers import pipeline as hf_pipeline

            if whisper_holder["pipe"] is None:
                whisper_holder["pipe"] = hf_pipeline("automatic-speech-recognition", model="openai/whisper-small", device="cpu")
            arr, _ = read_audio_file(wav_p, target_sr=16000)
            out = whisper_holder["pipe"]({"array": arr.mean(axis=1).astype(np.float32), "sampling_rate": 16000}, generate_kwargs={"language": "finnish", "task": "transcribe"})
            return str(out.get("text", "")).strip()
        except Exception:
            return ""

    mj_guide = render_notes_to_guide(_build_musta_joulu_eval_guide(), 14.0, sample_rate=48000, attack_ms=8.0, release_ms=14.0)
    mel_guide = render_notes_to_guide(_build_eval_melody(), 16.0, sample_rate=48000)
    sp_guide = render_notes_to_guide(_build_spoken_eval_guide(), 10.0, sample_rate=48000, attack_ms=14.0, release_ms=20.0)
    mj_p, mel_p, sp_p = eval_dir / "eval_mj.wav", eval_dir / "eval_mel.wav", eval_dir / "eval_sp.wav"
    write_audio_file(mj_p, mj_guide, 48000)
    write_audio_file(mel_p, mel_guide, 48000)
    write_audio_file(sp_p, sp_guide, 48000)

    eval_specs = [
        {"key": "voc_fi_musta_joulu", "guide_path": mj_p, "guide_arr": mj_guide, "dur": 14.0, "caption": "solo expressive clear smooth legato baritone male singing voice in finnish, crisp native finnish articulation, clean dry studio acapella vocals only, no instruments", "lyrics": "[Chorus]\nMustaa joulua!\nTähti kuusen latvassa,\nsähköpalon vaara,\nulkona vain pelkkää räntää.", "lang": "fi", "ref_wav": None, "cfg": 2.6, "seed": 5101},
        {"key": "voc_fi_sing", "guide_path": mel_p, "guide_arr": mel_guide, "dur": 16.0, "caption": "solo expressive clear female pop singing voice in finnish, crisp native finnish articulation, clean dry studio acapella vocals only, no instruments", "lyrics": "[Chorus]\nOnko oikein kysyä\nmiksi minut on tehty tällaiseksi\nolen kaunis ja vahva\nja laulan tämän yön yli", "lang": "fi", "ref_wav": None, "cfg": 2.6, "seed": 5102},
        {"key": "voc_fi_spoken", "guide_path": sp_p, "guide_arr": sp_guide, "dur": 10.0, "caption": "solo dry natural baritone male spoken word voice in finnish, clear crisp native finnish pronunciation, dry studio vocal only, no singing, no instruments", "lyrics": "[Spoken Word]\nOstithan niitä konvehteja, minne ne lastasit kun en enää löydä niitä?", "lang": "fi", "ref_wav": None, "cfg": 2.3, "seed": 5103},
        {"key": "voc_en_sing", "guide_path": mel_p, "guide_arr": mel_guide, "dur": 16.0, "caption": "solo expressive female alto pop singing voice in english, clean dry studio acapella vocals only, no instruments", "lyrics": "[Chorus]\nWhere the north wind meets the sea\nCome my darling homeward bound\nIn the silence hear the melody\nSoftly calling out your name", "lang": "en", "ref_wav": en_ref_wav, "cfg": 2.5, "seed": 5104},
    ]

    def _run_eval(tag: str) -> dict[str, Any]:
        model.decoder.eval()
        model.encoder.lyric_encoder.eval()
        metrics: dict[str, Any] = {}
        fi_cers: list[float] = []
        for spec in eval_specs:
            params = GenerationParams(
                task_type="lego", instruction=SUPER_INSTRUMENT_INSTRUCTION, src_audio=str(spec["guide_path"]),
                reference_audio=spec["ref_wav"], repainting_start=0.0, repainting_end=spec["dur"],
                caption=spec["caption"], lyrics=spec["lyrics"], instrumental=False, vocal_language=spec["lang"],
                duration=spec["dur"], inference_steps=32, guidance_scale=spec["cfg"], use_adg=True, shift=3.0, seed=spec["seed"], thinking=False,
            )
            res = generate_music(dit, llm_handler=None, params=params, config=GenerationConfig(batch_size=1, use_random_seed=False, seeds=[spec["seed"]], audio_format="wav"), save_dir=str(eval_dir / "tmp"))
            if not res.success or not res.audios:
                continue
            out_flac = eval_dir / f"{tag}_{spec['key']}.flac"
            gen_arr, sr = read_audio_file(Path(res.audios[0]["path"]), target_sr=48000)
            sf.write(out_flac, gen_arr, sr)
            pf = measure_pitch_fidelity(spec["guide_arr"], gen_arr, 48000, fmin=70.0)
            entry: dict[str, Any] = {"file": out_flac.name, "oct_fold": round(float(pf["within_1_semitone_octave_folded"]), 4)}
            if spec["lang"] == "fi":
                hyp = _transcribe_fi(out_flac)
                cer_rep = compute_finnish_cer(spec["lyrics"], hyp)
                entry.update({"whisper_fi": hyp, "cer": cer_rep["cer"]})
                if spec["key"] in ("voc_fi_musta_joulu", "voc_fi_sing"):
                    fi_cers.append(float(cer_rep["cer"]))
            metrics[spec["key"]] = entry
        if fi_cers:
            metrics["mean_fi_sing_cer"] = round(sum(fi_cers) / len(fi_cers), 4)
        return metrics

    def _save_dual(dst: Path) -> None:
        dst.mkdir(parents=True, exist_ok=True)
        model.decoder.save_pretrained(str(dst))
        (dst / LYRIC_ENCODER_LORA_SUBDIR).mkdir(parents=True, exist_ok=True)
        model.encoder.lyric_encoder.save_pretrained(str(dst / LYRIC_ENCODER_LORA_SUBDIR))

    def _batch_loss(samples: list[dict[str, Any]], apply_cfg_drop: bool) -> torch.Tensor:
        B = len(samples)
        max_T = max(s["target_latents"].shape[0] for s in samples)
        max_Ly = max(s["lyric_embeds"].shape[0] for s in samples)
        max_Lt = max(s["text_proj"].shape[0] for s in samples)
        max_Lr = max(s["timbre_embs"].shape[0] for s in samples)
        x0 = torch.zeros((B, max_T, 64), dtype=dtype)
        ctx = torch.zeros((B, max_T, 128), dtype=dtype)
        attn = torch.zeros((B, max_T), dtype=dtype)
        lyr_emb = torch.zeros((B, max_Ly, samples[0]["lyric_embeds"].shape[1]), dtype=dtype)
        lyr_mask = torch.zeros((B, max_Ly), dtype=torch.long)
        txt_proj = torch.zeros((B, max_Lt, samples[0]["text_proj"].shape[1]), dtype=dtype)
        txt_mask = torch.zeros((B, max_Lt), dtype=torch.long)
        tim_emb = torch.zeros((B, max_Lr, samples[0]["text_proj"].shape[1]), dtype=dtype)
        tim_mask = torch.zeros((B, max_Lr), dtype=torch.long)
        for i, s in enumerate(samples):
            t_l, ly_l, lt_l, lr_l = s["target_latents"].shape[0], s["lyric_embeds"].shape[0], s["text_proj"].shape[0], s["timbre_embs"].shape[0]
            x0[i, :t_l], ctx[i, :t_l], attn[i, :t_l] = s["target_latents"].to(dtype), s["context_latents"].to(dtype), 1.0
            lyr_emb[i, :ly_l], lyr_mask[i, :ly_l] = s["lyric_embeds"].to(dtype), 1
            txt_proj[i, :lt_l], txt_mask[i, :lt_l] = s["text_proj"].to(dtype), 1
            tim_emb[i, :lr_l], tim_mask[i, :lr_l] = s["timbre_embs"].to(dtype), 1
        x0, ctx, attn = x0.to(device), ctx.to(device), attn.to(device)
        lyr_emb, lyr_mask = lyr_emb.to(device), lyr_mask.to(device)
        txt_proj, txt_mask = txt_proj.to(device), txt_mask.to(device)
        tim_emb, tim_mask = tim_emb.to(device), tim_mask.to(device)

        with torch.autocast(device_type="cuda", dtype=dtype):
            lyr_hs = model.encoder.lyric_encoder(inputs_embeds=lyr_emb, attention_mask=lyr_mask).last_hidden_state
            enc_hs, enc_mask = _pack_sequences_live(lyr_hs, tim_emb, lyr_mask, tim_mask)
            enc_hs, enc_mask = _pack_sequences_live(enc_hs, txt_proj, enc_mask, txt_mask)
            if apply_cfg_drop and cfg_dropout > 0.0:
                enc_hs = torch.where(torch.rand((B, 1, 1), device=device) < cfg_dropout, null_emb.expand_as(enc_hs), enc_hs)
            x1 = torch.randn_like(x0)
            t = torch.sigmoid(torch.randn((B,), device=device, dtype=torch.float32)).clamp(1e-3, 1.0 - 1e-3).to(dtype)
            xt = t.view(B, 1, 1) * x1 + (1.0 - t.view(B, 1, 1)) * x0
            pred_v = model.decoder(hidden_states=xt, timestep=t, timestep_r=t, attention_mask=attn, encoder_hidden_states=enc_hs, encoder_attention_mask=enc_mask.to(dtype), context_latents=ctx)[0]
            sq_err = (pred_v.float() - (x1 - x0).float()) ** 2
            mask3 = attn.float().unsqueeze(-1)
            return (sq_err * mask3).sum() / (mask3.sum() * 64.0 + 1e-8)

    lyric_params = [p for p in model.encoder.lyric_encoder.parameters() if p.requires_grad]
    decoder_params = [p for p in model.decoder.parameters() if p.requires_grad]
    all_trainable = lyric_params + decoder_params
    optimizer = torch.optim.AdamW([{"params": lyric_params, "lr": lyric_lr, "weight_decay": 0.01}, {"params": decoder_params, "lr": decoder_lr, "weight_decay": 0.01}])
    batches_per_epoch = max(1, math.ceil(epoch_samples / batch_size))
    total_opt_steps = max(1, (batches_per_epoch * epochs) // max(1, grad_accum))
    warmup_steps = max(10, int(0.05 * total_opt_steps))
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer,
        lr_lambda=lambda st: (st + 1) / warmup_steps if st < warmup_steps else 0.1 + 0.9 * 0.5 * (1.0 + math.cos(math.pi * min(1.0, (st - warmup_steps) / max(1, total_opt_steps - warmup_steps)))),
    )

    eval_history: dict[str, Any] = {"epoch_00": _run_eval("epoch_00")}
    vol.commit()
    best_cer = float(eval_history["epoch_00"].get("mean_fi_sing_cer", 1.0))
    best_epoch = 0

    for epoch in range(1, epochs + 1):
        model.encoder.lyric_encoder.train()
        model.decoder.train()
        idx_list = build_stage5_vocal_epoch_indices(train_inst_codes, epoch_size=epoch_samples, fi_ratio=fi_ratio, seed=seed + epoch)
        optimizer.zero_grad(set_to_none=True)
        n_b = 0
        for b_i in range(0, len(idx_list), batch_size):
            loss = _batch_loss([train_data[i] for i in idx_list[b_i : b_i + batch_size]], apply_cfg_drop=True)
            (loss / float(grad_accum)).backward()
            n_b += 1
            if n_b % grad_accum == 0 or (b_i + batch_size) >= len(idx_list):
                torch.nn.utils.clip_grad_norm_(all_trainable, 1.0)
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad(set_to_none=True)
        if epoch % eval_every == 0 or epoch == epochs:
            _save_dual(run_dir / f"epoch_{epoch:03d}" / "adapter")
            ep_eval = _run_eval(f"epoch_{epoch:03d}")
            eval_history[f"epoch_{epoch:03d}"] = ep_eval
            cur_cer = float(ep_eval.get("mean_fi_sing_cer", 1.0))
            if cur_cer <= best_cer:
                best_cer, best_epoch = cur_cer, epoch
                _save_dual(run_dir / "best" / "adapter")
            vol.commit()

    _save_dual(run_dir / "final" / "adapter")
    summary = {"run_name": run_name, "best_epoch": best_epoch, "best_fi_sing_cer": best_cer, "eval_history": eval_history}
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    vol.commit()
    return summary


@app.local_entrypoint()
def main(stage: str = "all", run_name: str = "stage5_fi_vocal_xl", epochs: int = 16) -> None:
    if stage in ("preprocess", "all"):
        print(json.dumps(preprocess_stage5.remote(run_name=run_name), indent=2))
    if stage in ("train", "all"):
        print(json.dumps(train_stage5.remote(run_name=run_name, epochs=epochs), indent=2))
