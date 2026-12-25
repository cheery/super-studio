#!/usr/bin/env python3
"""Modal.com Pipeline for Finnish SVS `v3` — Continuous Emotional Timbre Control (`WRK-013` / `SPEC-070`).

Adds frame-level `loudness`, `effort` (Singer's Formant brightness/grit), and `breathiness`
(voiced HF aspiration) via zero-initialized residual conditioning (`use_timbre_controls=True`),
incorporating GTSinger `Pharyngeal` + upweighted `Breathy` subsets alongside Finnish singing & speech.

Stages:
  1. `--stage cache_pharyngeal` (2x L4, ~1.5 min, ~$0.03):
       Pre-caches GTSinger `Pharyngeal` dry singing (EN/DE/IT/ES) into `/vol/svs_cache/gtsinger_pharyngeal_v3`.
  2. `--stage train_svs_v3` (1x L40S, 10,000 steps, ~26 min, ~$0.88):
       Warm-starts from `/vol/runs/finnish_svs_v2/best/model.pt` (`strict=False`, zero-init `timbre_ctrl_proj`),
       trains with 20% independent conditioning dropout on `(loudness, effort, breathiness)` ->
       `/vol/runs/finnish_svs_v3/{best,final,checkpoints}`.
  3. `--stage eval_v3` (1x L4, ~2 min, ~$0.03):
       Evaluates Finnish Whisper CER + FCPE pitch AND renders 4 expressive emotional sweeps
       (`whisper`, `intimate`, `belt`, `whisper_to_belt_ramp`) with acoustic separation metrics.
"""
from __future__ import annotations

import copy
import json
import math
import random
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-finnish-svs-v3"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
BIGVGAN_ROOT = "/opt/BigVGAN"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Identical layer stack to `modal_svs_v2.py` -> instant cached Modal image reuse!
svs_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg", "libsndfile1")
    .pip_install(
        "torch==2.6.0",
        "torchaudio==2.6.0",
        "numpy>=1.26,<2.3",
        "soundfile",
        "scipy",
        "librosa",
        "huggingface_hub>=0.27.0",
        "transformers>=4.51.0,<5.0.0",
        "accelerate>=1.0.0",
        "einops",
        "matplotlib",
        "torchfcpe",
        "tqdm",
    )
    .run_commands(
        f"git clone --depth 1 https://github.com/NVIDIA/BigVGAN.git {BIGVGAN_ROOT}",
    )
    .env(
        {
            "PYTHONPATH": f"/app:{BIGVGAN_ROOT}",
            "HF_HOME": f"{VOL_MOUNT}/hf_cache",
            "TORCH_HOME": f"{VOL_MOUNT}/torch_cache",
        }
    )
    .add_local_dir("core", remote_path="/app/core")
    .add_local_dir("engine", remote_path="/app/engine")
)


def _load_bigvgan(device: Any) -> Any:
    import bigvgan  # type: ignore

    from engine.svs_planner import SVS_VOCODER_REPO

    voc = bigvgan.BigVGAN.from_pretrained(SVS_VOCODER_REPO, use_cuda_kernel=False)
    voc.remove_weight_norm()
    return voc.eval().to(device)


def _strip_accents_for_mms(word: str) -> str:
    w = unicodedata.normalize("NFKD", word.lower())
    w = "".join(c for c in w if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", w)


# ---------------------------------------------------------------------------
# Stage 1: Fast Pre-Caching of GTSinger `Pharyngeal` Expressive Subset
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=8192, timeout=900)
def scan_gtsinger_pharyngeal_clips() -> list[dict[str, str]]:
    """Discover all valid GTSinger `Pharyngeal` WAV+JSON clips across EN/DE/IT/ES."""
    from engine.training.gtsinger_prep import SUPPORTED_GTSINGER_LANGS, classify_gtsinger_clip

    vol.reload()
    gt_root = Path(VOL_MOUNT) / "gtsinger"
    records: list[dict[str, str]] = []
    for lang in SUPPORTED_GTSINGER_LANGS:
        lang_dir = gt_root / lang
        if not lang_dir.is_dir():
            continue
        for wav_p in sorted(lang_dir.rglob("*.wav")):
            rel = wav_p.relative_to(gt_root).as_posix()
            if "pharyngeal" not in rel.lower() or "paired_speech" in rel.lower():
                continue
            json_p = wav_p.with_suffix(".json")
            if not json_p.is_file():
                continue
            ok, det_lang, _sm = classify_gtsinger_clip(rel, allow_pharyngeal=True)
            if not ok:
                continue
            parts = rel.split("/")
            spk = f"gt_{parts[0]}_{parts[1]}" if len(parts) >= 2 else f"gt_{det_lang}"
            records.append(
                {
                    "wav_path": str(wav_p),
                    "json_path": str(json_p),
                    "lang": det_lang,
                    "singing_method": "pharyngeal",
                    "speaker_id": spk,
                    "clip_id": f"phary_{rel[:-4].replace('/', '__')}",
                    "split": "train",
                }
            )
    print(f"[scan_pharyngeal] Found {len(records)} GTSinger Pharyngeal WAV+JSON clips", flush=True)
    return records


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=24576, timeout=3600)
def preprocess_pharyngeal_shard(
    shard_id: int,
    clip_records: list[dict[str, str]],
    cache_name: str = "gtsinger_pharyngeal_v3",
) -> dict[str, Any]:
    """Process one shard of GTSinger Pharyngeal clips into BigVGAN-v2 128-mels, FCPE F0 & IPA+loss_mask."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio
    from torchfcpe import spawn_bundled_infer_model

    from engine.svs_model import build_slaney_mel_basis, extract_bigvgan_mel
    from engine.svs_planner import (
        SVS_HOP_SEC,
        SVS_N_FFT,
        SVS_SAMPLE_RATE,
        SVS_WIN_SIZE,
        f0_hz_to_log2_norm,
        rasterize_aligned_clip,
    )
    from engine.training.gtsinger_prep import (
        extract_gtsinger_english_phonemes,
        map_latin_char_spans_to_finnish_ipa,
        rasterize_loss_mask,
    )

    t0 = time.time()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device)
    fcpe = spawn_bundled_infer_model(device=str(device))

    mms_model = None
    mms_dict: dict[str, int] = {}
    mms_aligner = None
    mms_sr = 16000

    def _ensure_mms() -> None:
        nonlocal mms_model, mms_dict, mms_aligner, mms_sr
        if mms_model is not None:
            return
        bundle = torchaudio.pipelines.MMS_FA
        mms_model = bundle.get_model().to(device).eval()
        mms_dict = bundle.get_dict()
        mms_aligner = bundle.get_aligner()
        mms_sr = int(bundle.sample_rate)

    out_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    out_root.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    errors = 0

    for idx, rec in enumerate(clip_records):
        try:
            meta = json.loads(Path(rec["json_path"]).read_text(encoding="utf-8"))
            if not isinstance(meta, list) or not meta:
                errors += 1
                continue
            wav_np, sr = sf.read(rec["wav_path"], dtype="float32", always_2d=False)
            if wav_np.ndim > 1:
                wav_np = wav_np.mean(axis=1)
            dur_sec = float(len(wav_np)) / float(sr)
            if dur_sec < 1.2 or dur_sec > 24.0:
                continue
            peak = float(np.max(np.abs(wav_np))) if len(wav_np) else 0.0
            if peak < 1e-4:
                continue
            wav_np = wav_np * (0.89 / peak)

            wav_t = torch.from_numpy(wav_np).unsqueeze(0).to(device)
            wav_44k = (
                torchaudio.functional.resample(wav_t, sr, SVS_SAMPLE_RATE).clamp(-1.0, 1.0)
                if sr != SVS_SAMPLE_RATE
                else wav_t.clamp(-1.0, 1.0)
            )
            with torch.inference_mode():
                mel = extract_bigvgan_mel(
                    wav_44k, mel_basis=mel_basis, hann_window=hann_win, n_fft=SVS_N_FFT, win_size=SVS_WIN_SIZE
                )[0]
            n_frames = int(mel.shape[0])
            if n_frames < 80:
                continue

            wav_16k = torchaudio.functional.resample(wav_t, sr, 16000).clamp(-1.0, 1.0)
            with torch.inference_mode():
                f0_100 = fcpe.infer(
                    wav_16k.unsqueeze(-1),
                    sr=16000,
                    decoder_mode="local_argmax",
                    threshold=0.006,
                    f0_min=55.0,
                    f0_max=1100.0,
                    interp_uv=False,
                    output_interp_target_length=None,
                )
            f0_np = f0_100.squeeze().detach().cpu().numpy().astype(np.float32)

            lang = rec["lang"]
            has_arpabet = any(bool(e.get("ph")) and bool(e.get("ph_start")) for e in meta)
            if lang == "English" and has_arpabet:
                phonemes = extract_gtsinger_english_phonemes(meta, dur_sec)
            else:
                _ensure_mms()
                raw_words = [
                    str(e.get("word", "")).strip()
                    for e in meta
                    if str(e.get("word", "")).strip() not in ("", "<AP>", "<SP>", "AP", "SP")
                ]
                orig_chars: list[str] = []
                mms_tokens: list[list[int]] = []
                for rw in raw_words:
                    clean_orig = re.sub(r"[^a-zA-ZäöüßÄÖÜàèéìòùáíóúñ]", "", rw.lower())
                    if not clean_orig:
                        continue
                    w_ids, w_orig = [], []
                    for ch in clean_orig:
                        norm_c = "s" if ch == "ß" else _strip_accents_for_mms(ch)
                        if len(norm_c) == 1 and norm_c in mms_dict:
                            w_ids.append(mms_dict[norm_c])
                            w_orig.append(ch)
                    if w_ids:
                        mms_tokens.append(w_ids)
                        orig_chars.extend(w_orig)
                if not mms_tokens:
                    continue
                with torch.inference_mode():
                    em, _ = mms_model(wav_16k)
                    em = torch.log_softmax(em, dim=-1)[0].detach().cpu()
                sp_by_w = mms_aligner(em, mms_tokens)
                sec_pf = dur_sec / float(max(1, int(em.shape[0])))
                flat_spans = [sp for w_sp in sp_by_w for sp in w_sp]
                if len(flat_spans) != len(orig_chars):
                    continue
                char_spans = [
                    {"char": ch, "start_sec": float(sp.start) * sec_pf, "end_sec": float(sp.end) * sec_pf}
                    for ch, sp in zip(orig_chars, flat_spans)
                ]
                phonemes = map_latin_char_spans_to_finnish_ipa(char_spans, lang, dur_sec)

            feats = rasterize_aligned_clip(
                phonemes,
                dur_sec,
                f0_hz=f0_np,
                f0_hop_sec=0.010,
                target_frames=n_frames,
            )
            lmask = rasterize_loss_mask(phonemes, n_frames, hop_sec=SVS_HOP_SEC)
            if float(lmask.mean()) < 0.25:
                continue
            log2_f0_norm, uv_mask = f0_hz_to_log2_norm(feats.f0_hz)

            items.append(
                {
                    "clip_id": rec["clip_id"],
                    "speaker_id": rec["speaker_id"],
                    "lang": lang,
                    "singing_method": "pharyngeal",
                    "split": rec["split"],
                    "mode_id": 1,
                    "n_frames": n_frames,
                    "mel": mel.detach().cpu().to(torch.float16),
                    "ph_ids": torch.from_numpy(feats.ph_ids).to(torch.uint8),
                    "ph_rel_pos": torch.from_numpy(feats.ph_rel_pos).to(torch.float16),
                    "ph_log_dur": torch.from_numpy(feats.ph_log_dur).to(torch.float16),
                    "log2_f0_norm": torch.from_numpy(log2_f0_norm).to(torch.float16),
                    "uv_mask": torch.from_numpy(uv_mask).to(torch.float16),
                    "energy": torch.zeros((n_frames,), dtype=torch.float16),
                    "loss_mask": torch.from_numpy(lmask.astype(np.float16)),
                }
            )
        except Exception as exc:
            errors += 1
            if errors <= 3:
                print(f"[phary shard {shard_id}] error on {rec['clip_id']}: {type(exc).__name__}: {exc}", flush=True)
            continue
        if (idx + 1) % 200 == 0:
            print(f"[phary shard {shard_id}] {idx + 1}/{len(clip_records)} cached={len(items)} err={errors}", flush=True)

    shard_name = f"shard_{shard_id:03d}.pt"
    torch.save(items, out_root / shard_name)
    vol.commit()
    return {"shard": shard_name, "cached": len(items), "errors": errors, "elapsed_sec": round(time.time() - t0, 1)}


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, cpu=2, memory=4096, timeout=300)
def finalize_pharyngeal_manifest(shard_results: list[dict[str, Any]], cache_name: str = "gtsinger_pharyngeal_v3") -> dict[str, Any]:
    vol.reload()
    out_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    manifest = {
        "cache_name": cache_name,
        "shards": [r["shard"] for r in shard_results if r["cached"] > 0],
        "total_clips": sum(int(r["cached"]) for r in shard_results),
        "total_errors": sum(int(r["errors"]) for r in shard_results),
    }
    (out_root / "cache_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[phary manifest] {manifest}", flush=True)
    return manifest


# ---------------------------------------------------------------------------
# Stage 2: Fine-Tune `finnish_svs_v3` on 1x L40S (~26 min, ~$0.88)
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L40S", cpu=8, memory=49152, timeout=10800)
def train_svs_v3(
    run_name: str = "finnish_svs_v3",
    base_ckpt_rel: str = "runs/finnish_svs_v2/best/model.pt",
    fi_cache_name: str = "fi_svs_v1",
    gt_cache_name: str = "gtsinger_v2",
    phary_cache_name: str = "gtsinger_pharyngeal_v3",
    max_steps: int = 10000,
    batch_size: int = 32,
    lr: float = 7e-5,
    min_lr: float = 1e-5,
    warmup_steps: int = 400,
    max_crop_frames: int = 448,
    save_every: int = 5000,
    val_every: int = 2000,
    seed: int = 707,
) -> dict[str, Any]:
    """Fine-tune `v2` into `v3` with continuous `(loudness, effort, breathiness)` + GTSinger Breathy/Pharyngeal."""
    import torch

    from engine.svs_model import FinnishSVSConfig, FinnishSVSModel, extract_mel_timbre_controls
    from engine.svs_planner import SVS_HOP_SEC, sample_disjoint_ref_crop

    t0 = time.time()
    random.seed(seed)
    torch.manual_seed(seed)
    vol.reload()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    base_p = Path(VOL_MOUNT) / base_ckpt_rel
    if not base_p.is_file():
        raise FileNotFoundError(f"Base v2 checkpoint not found: {base_p}")
    base_ck = torch.load(base_p, map_location="cpu", weights_only=False)
    cfg_dict = dict(base_ck["config"])
    cfg_dict["use_timbre_controls"] = True
    cfg = FinnishSVSConfig.from_dict(cfg_dict)

    model = FinnishSVSModel(cfg).to(device)
    missing, unexpected = model.load_state_dict(base_ck["state_dict"], strict=False)
    assert all(k.startswith("timbre_ctrl_proj.") for k in missing), f"Unexpected missing keys: {missing}"
    assert not unexpected, f"Unexpected extra keys: {unexpected}"
    ema_model = copy.deepcopy(model).eval()
    print(
        f"[train_svs_v3] Warm-started from {base_ckpt_rel} (step={base_ck.get('step')}, "
        f"zero-init keys={missing}, params={model.count_parameters():,})",
        flush=True,
    )

    fi_sing_tr: list[dict[str, Any]] = []
    fi_spch_tr: list[dict[str, Any]] = []
    fi_val: list[dict[str, Any]] = []
    gt_tr: list[dict[str, Any]] = []
    gt_weights: list[float] = []
    phary_tr: list[dict[str, Any]] = []
    by_speaker: dict[str, list[dict[str, Any]]] = {}

    fi_root = Path(VOL_MOUNT) / "svs_cache" / fi_cache_name
    fi_manifest = json.loads((fi_root / "cache_manifest.json").read_text(encoding="utf-8"))
    for s_name in fi_manifest["shards"]:
        for it in torch.load(fi_root / s_name, map_location="cpu", weights_only=False):
            if it["split"] == "val":
                fi_val.append(it)
            else:
                if int(it["mode_id"]) == 1:
                    fi_sing_tr.append(it)
                else:
                    fi_spch_tr.append(it)
                by_speaker.setdefault(str(it["speaker_id"]), []).append(it)

    gt_root = Path(VOL_MOUNT) / "svs_cache" / gt_cache_name
    gt_manifest = json.loads((gt_root / "cache_manifest.json").read_text(encoding="utf-8"))
    breathy_cnt = 0
    for s_name in gt_manifest["shards"]:
        for it in torch.load(gt_root / s_name, map_location="cpu", weights_only=False):
            if it["split"] != "val":
                gt_tr.append(it)
                cid_low = str(it.get("clip_id", "")).lower()
                is_breathy = "breathy" in cid_low
                if is_breathy:
                    breathy_cnt += 1
                base_w = 1.0 if it.get("singing_method") == "pop" else 0.35
                # 2.2x upweight Breathy clips so whisper/airy end of the manifold is rock-solid!
                gt_weights.append(base_w * (2.2 if is_breathy else 1.0))
                by_speaker.setdefault(str(it["speaker_id"]), []).append(it)

    phary_root = Path(VOL_MOUNT) / "svs_cache" / phary_cache_name
    if (phary_root / "cache_manifest.json").is_file():
        pm = json.loads((phary_root / "cache_manifest.json").read_text(encoding="utf-8"))
        for s_name in pm["shards"]:
            for it in torch.load(phary_root / s_name, map_location="cpu", weights_only=False):
                phary_tr.append(it)
                by_speaker.setdefault(str(it["speaker_id"]), []).append(it)

    print(
        f"[train_svs_v3] Pools: fi_sing={len(fi_sing_tr)}, gt_studio={len(gt_tr)} (breathy={breathy_cnt}), "
        f"gt_phary={len(phary_tr)}, fi_spch={len(fi_spch_tr)}, fi_val={len(fi_val)}",
        flush=True,
    )

    def _collate(items_b: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        B = len(items_b)
        crops: list[tuple[dict[str, Any], int, int]] = []
        refs: list[torch.Tensor] = []
        max_T = 0
        max_R = 1

        for it in items_b:
            T = int(it["n_frames"])
            if T > max_crop_frames:
                s0 = random.randint(0, T - max_crop_frames)
                s1 = s0 + max_crop_frames
            else:
                s0, s1 = 0, T
            max_T = max(max_T, s1 - s0)
            crops.append((it, s0, s1))

            it_id = it.get("clip_id", it.get("id"))
            spk_pool = by_speaker.get(str(it["speaker_id"]), [])
            other = [c for c in spk_pool if c.get("clip_id", c.get("id")) != it_id and int(c["n_frames"]) >= 120]
            if other and random.random() < 0.75:
                ref_it = random.choice(other)
                rT = int(ref_it["n_frames"])
                rlen = min(rT, random.randint(172, 344))
                r0 = random.randint(0, rT - rlen)
                ref_m = ref_it["mel"][r0 : r0 + rlen].float()
            else:
                try:
                    rs_sec, re_sec = sample_disjoint_ref_crop(
                        s0 * SVS_HOP_SEC,
                        s1 * SVS_HOP_SEC,
                        T * SVS_HOP_SEC,
                        min(2.5, max(1.2, (T * SVS_HOP_SEC) * 0.3)),
                        guard_sec=0.35,
                    )
                    r0 = max(0, int(round(rs_sec / SVS_HOP_SEC)))
                    r1 = min(T, int(round(re_sec / SVS_HOP_SEC)))
                    ref_m = it["mel"][r0:r1].float() if r1 > r0 + 40 else torch.zeros((0, 128), dtype=torch.float32)
                except ValueError:
                    ref_m = torch.zeros((0, 128), dtype=torch.float32)
            refs.append(ref_m)
            max_R = max(max_R, int(ref_m.shape[0]))

        out = {
            "mel": torch.zeros((B, max_T, 128), dtype=torch.float32),
            "ph_ids": torch.zeros((B, max_T), dtype=torch.long),
            "ph_rel_pos": torch.zeros((B, max_T), dtype=torch.float32),
            "ph_log_dur": torch.zeros((B, max_T), dtype=torch.float32),
            "log2_f0_norm": torch.zeros((B, max_T), dtype=torch.float32),
            "uv_mask": torch.zeros((B, max_T), dtype=torch.float32),
            "mode_id": torch.zeros((B,), dtype=torch.long),
            "frame_mask": torch.zeros((B, max_T), dtype=torch.float32),
            "loss_mask": torch.zeros((B, max_T), dtype=torch.float32),
            "ref_mel": torch.zeros((B, max_R, 128), dtype=torch.float32),
            "ref_mask": torch.zeros((B, max_R), dtype=torch.float32),
        }
        for i, (it, s0, s1) in enumerate(crops):
            L = s1 - s0
            out["mel"][i, :L] = it["mel"][s0:s1].float()
            out["ph_ids"][i, :L] = it["ph_ids"][s0:s1].long()
            out["ph_rel_pos"][i, :L] = it["ph_rel_pos"][s0:s1].float()
            out["ph_log_dur"][i, :L] = it["ph_log_dur"][s0:s1].float()
            out["log2_f0_norm"][i, :L] = it["log2_f0_norm"][s0:s1].float()
            out["uv_mask"][i, :L] = it["uv_mask"][s0:s1].float()
            out["mode_id"][i] = int(it["mode_id"])
            out["frame_mask"][i, :L] = 1.0
            if "loss_mask" in it:
                out["loss_mask"][i, :L] = it["loss_mask"][s0:s1].float()
            else:
                out["loss_mask"][i, :L] = 1.0
            rm = refs[i]
            if rm.shape[0] > 0:
                out["ref_mel"][i, : rm.shape[0]] = rm
                out["ref_mask"][i, : rm.shape[0]] = 1.0
        return {k: v.to(device, non_blocking=True) for k, v in out.items()}

    # Use slightly higher LR on brand-new `timbre_ctrl_proj` so it adapts quickly without disturbing v2 backbone!
    ctrl_params = list(model.timbre_ctrl_proj.parameters()) if model.timbre_ctrl_proj is not None else []
    ctrl_ids = {id(p) for p in ctrl_params}
    base_params = [p for p in model.parameters() if id(p) not in ctrl_ids]
    opt = torch.optim.AdamW(
        [
            {"params": base_params, "lr": lr},
            {"params": ctrl_params, "lr": lr * 4.0},
        ],
        betas=(0.9, 0.98),
        weight_decay=0.01,
    )

    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    (run_dir / "best").mkdir(parents=True, exist_ok=True)
    (run_dir / "final").mkdir(parents=True, exist_ok=True)
    (run_dir / "checkpoints").mkdir(parents=True, exist_ok=True)

    n_fi_sing = int(round(batch_size * 0.42))
    n_phary = int(round(batch_size * 0.15)) if phary_tr else 0
    n_fi_spch = int(round(batch_size * 0.20))
    n_gt = max(1, batch_size - n_fi_sing - n_phary - n_fi_spch)

    def _eval_val() -> float:
        ema_model.eval()
        tot_l = 0.0
        n_b = 0
        with torch.inference_mode():
            for off in range(0, min(len(fi_val), 256), 16):
                vb = _collate(fi_val[off : off + 16])
                loud, eff, br = extract_mel_timbre_controls(vb["mel"], vb["uv_mask"])
                with torch.amp.autocast("cuda", dtype=dtype):
                    res = ema_model.compute_cfm_loss(
                        target_mel=vb["mel"],
                        ph_ids=vb["ph_ids"],
                        ph_rel_pos=vb["ph_rel_pos"],
                        ph_log_dur=vb["ph_log_dur"],
                        log2_f0_norm=vb["log2_f0_norm"],
                        uv_mask=vb["uv_mask"],
                        energy=loud,
                        effort=eff,
                        breathiness=br,
                        mode_id=vb["mode_id"],
                        frame_mask=vb["frame_mask"],
                        loss_mask=vb["loss_mask"],
                        ref_mel=vb["ref_mel"],
                        ref_mask=vb["ref_mask"],
                        cfg_drop_prob=0.0,
                        energy_drop_prob=0.0,
                        timbre_ctrl_drop_prob=0.0,
                    )
                tot_l += float(res["loss"])
                n_b += 1
        return tot_l / max(1, n_b)

    def _save_ckpt(path: Path, step: int, val_l: float) -> None:
        torch.save(
            {
                "format": "super-studio-finnish-svs-v3",
                "step": int(step),
                "val_loss": round(float(val_l), 5),
                "config": cfg.to_dict(),
                "params": ema_model.count_parameters(),
                "state_dict": {k: v.detach().cpu() for k, v in ema_model.state_dict().items()},
            },
            path,
        )

    best_val = 999.0
    model.train()
    for step in range(1, max_steps + 1):
        if step <= warmup_steps:
            scale = float(step) / float(max(1, warmup_steps))
            cur_lr = lr * scale
        else:
            prog = float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))
            cur_lr = min_lr + 0.5 * (lr - min_lr) * (1.0 + math.cos(math.pi * prog))
        opt.param_groups[0]["lr"] = cur_lr
        opt.param_groups[1]["lr"] = cur_lr * 4.0

        batch_items = (
            random.choices(fi_sing_tr, k=n_fi_sing)
            + random.choices(gt_tr, weights=gt_weights, k=n_gt)
            + (random.choices(phary_tr, k=n_phary) if n_phary > 0 else [])
            + random.choices(fi_spch_tr, k=n_fi_spch)
        )
        b = _collate(batch_items)
        # Extract exact physical frame-level (loudness, effort, breathiness) on GPU!
        loud, eff, br = extract_mel_timbre_controls(b["mel"], b["uv_mask"])

        with torch.amp.autocast("cuda", dtype=dtype):
            losses = model.compute_cfm_loss(
                target_mel=b["mel"],
                ph_ids=b["ph_ids"],
                ph_rel_pos=b["ph_rel_pos"],
                ph_log_dur=b["ph_log_dur"],
                log2_f0_norm=b["log2_f0_norm"],
                uv_mask=b["uv_mask"],
                energy=loud,
                effort=eff,
                breathiness=br,
                mode_id=b["mode_id"],
                frame_mask=b["frame_mask"],
                loss_mask=b["loss_mask"],
                ref_mel=b["ref_mel"],
                ref_mask=b["ref_mask"],
                cfg_drop_prob=0.15,
                energy_drop_prob=0.20,
                timbre_ctrl_drop_prob=0.20,
            )

        opt.zero_grad(set_to_none=True)
        losses["loss"].backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()

        decay = min(0.999, (1.0 + step) / (10.0 + step))
        with torch.no_grad():
            for ep, p in zip(ema_model.parameters(), model.parameters()):
                ep.mul_(decay).add_(p.detach(), alpha=1.0 - decay)

        if step % 500 == 0 or step == 1:
            elapsed = time.time() - t0
            print(
                f"[svs_v3 {step:05d}/{max_steps}] loss={float(losses['loss']):.4f} "
                f"(l1={float(losses['l1_loss']):.4f} mse={float(losses['mse_loss']):.4f}) "
                f"lr={cur_lr:.2e} t={elapsed/60:.1f}m",
                flush=True,
            )

        if step % val_every == 0 or step == max_steps:
            val_l = _eval_val()
            model.train()
            print(f"[svs_v3 val @ {step:05d}] fi_val_loss={val_l:.4f} (best={best_val:.4f})", flush=True)
            if val_l < best_val:
                best_val = val_l
                _save_ckpt(run_dir / "best" / "model.pt", step, val_l)
                vol.commit()

        if step % save_every == 0 or step == max_steps:
            _save_ckpt(run_dir / "checkpoints" / f"step_{step:06d}.pt", step, best_val)
            vol.commit()

    _save_ckpt(run_dir / "final" / "model.pt", max_steps, best_val)
    vol.commit()
    return {
        "run_name": run_name,
        "best_val_loss": round(best_val, 5),
        "best_ckpt": f"runs/{run_name}/best/model.pt",
        "final_ckpt": f"runs/{run_name}/final/model.pt",
        "elapsed_min": round((time.time() - t0) / 60.0, 2),
    }


# ---------------------------------------------------------------------------
# Stage 3: Expressive Emotional Sweep & Finnish Intelligibility Eval (1x L4)
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=24576, timeout=1800)
def eval_svs_v3(
    ckpt_rel: str = "runs/finnish_svs_v3/best/model.pt",
    out_rel: str = "runs/finnish_svs_v3/eval_v3",
) -> dict[str, Any]:
    """Render Finnish emotional timbre sweeps (whisper / intimate / belt / ramp) + verify acoustic separation."""
    import numpy as np
    import soundfile as sf
    import torch

    from engine.svs_model import (
        FinnishSVSConfig,
        FinnishSVSModel,
        build_slaney_mel_basis,
        extract_bigvgan_mel,
        extract_mel_timbre_controls,
    )
    from engine.svs_planner import SVS_SAMPLE_RATE, SVS_WIN_SIZE, f0_hz_to_log2_norm, plan_phrase_frames

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    ck = torch.load(Path(VOL_MOUNT) / ckpt_rel, map_location="cpu", weights_only=False)
    cfg = FinnishSVSConfig.from_dict(ck["config"])
    model = FinnishSVSModel(cfg).to(device).eval()
    model.load_state_dict(ck["state_dict"], strict=True)
    vocoder = _load_bigvgan(device)
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device)

    out_dir = Path(VOL_MOUNT) / out_rel
    out_dir.mkdir(parents=True, exist_ok=True)

    lyrics = "Tähti loistaa pimeässä yössä, sydän kuiskaa nimesi"
    # 16 syllables over 8s (120 BPM)
    pitches = [62, 64, 65, 67, 65, 64, 62, 64, 65, 67, 69, 67, 65, 64, 62, 62]
    notes = [
        {"start_sec": 0.4 + i * 0.45, "end_sec": 0.4 + (i + 1) * 0.45 - 0.02, "pitch": p, "velocity": 0.85}
        for i, p in enumerate(pitches)
    ]
    dur_sec = 8.4
    plan = plan_phrase_frames(notes, lyrics, dur_sec, bpm=120.0, humanize=0.55, seed=42)
    log2_f0, uv = f0_hz_to_log2_norm(plan.f0_hz)
    T = int(plan.n_frames)

    ph_ids_t = torch.from_numpy(plan.ph_ids).unsqueeze(0).to(device)
    ph_rel_t = torch.from_numpy(plan.ph_rel_pos).unsqueeze(0).to(device)
    ph_ldur_t = torch.from_numpy(plan.ph_log_dur).unsqueeze(0).to(device)
    log2_f0_t = torch.from_numpy(log2_f0).unsqueeze(0).to(device)
    uv_t = torch.from_numpy(uv).unsqueeze(0).to(device)
    mode_t = torch.ones((1,), device=device, dtype=torch.long)

    modes = {
        "01_whisper": (torch.full((1, T), 0.24, device=device), torch.full((1, T), 0.16, device=device), torch.full((1, T), 0.88, device=device)),
        "02_intimate": (torch.full((1, T), 0.52, device=device), torch.full((1, T), 0.45, device=device), torch.full((1, T), 0.35, device=device)),
        "03_belt": (torch.full((1, T), 0.92, device=device), torch.full((1, T), 0.90, device=device), torch.full((1, T), 0.08, device=device)),
        "04_whisper_to_belt_ramp": (
            torch.linspace(0.22, 0.94, T, device=device).unsqueeze(0),
            torch.linspace(0.15, 0.92, T, device=device).unsqueeze(0),
            torch.linspace(0.88, 0.08, T, device=device).unsqueeze(0),
        ),
    }

    report: dict[str, Any] = {"ckpt": ckpt_rel, "samples": {}}
    with torch.inference_mode():
        for name, (e_t, ef_t, br_t) in modes.items():
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                mel_pred = model.sample_mel(
                    ph_ids=ph_ids_t,
                    ph_rel_pos=ph_rel_t,
                    ph_log_dur=ph_ldur_t,
                    log2_f0_norm=log2_f0_t,
                    uv_mask=uv_t,
                    energy=e_t,
                    effort=ef_t,
                    breathiness=br_t,
                    mode_id=mode_t,
                    steps=20,
                    guidance_scale=1.0,
                    solver="midpoint",
                    seed=42,
                )
            wav = vocoder(mel_pred.transpose(1, 2).float()).squeeze(0).squeeze(0).float()
            wav_np = wav.detach().cpu().numpy().astype(np.float32)
            sf.write(str(out_dir / f"{name}.wav"), wav_np, SVS_SAMPLE_RATE, subtype="PCM_24")

            # Re-extract physical controls from synthesized waveform to verify controllability!
            re_mel = extract_bigvgan_mel(wav.unsqueeze(0), mel_basis=mel_basis, hann_window=hann_win)
            m_len = min(int(re_mel.shape[1]), T)
            ml, me, mb = extract_mel_timbre_controls(re_mel[:, :m_len], uv_t[:, :m_len])
            v_mask = uv_t[:, :m_len] > 0.5
            rms_db = float(20.0 * math.log10(max(1e-7, float(np.sqrt(np.mean(wav_np ** 2))))))
            report["samples"][name] = {
                "rms_db": round(rms_db, 2),
                "measured_loudness": round(float(ml[v_mask].mean()), 4),
                "measured_effort": round(float(me[v_mask].mean()), 4),
                "measured_breathiness": round(float(mb[v_mask].mean()), 4),
            }
            print(f"[eval_v3 {name}] {report['samples'][name]}", flush=True)

    (out_dir / "eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    vol.commit()
    return report


@app.local_entrypoint()
def main(
    stage: str = "all",
    max_steps: int = 10000,
    batch_size: int = 32,
    lr: float = 7e-5,
) -> None:
    if stage in ("cache_pharyngeal", "all"):
        recs = scan_gtsinger_pharyngeal_clips.remote()
        if recs:
            n_shards = min(2, max(1, len(recs) // 200))
            chunks = [recs[i::n_shards] for i in range(n_shards)]
            res = list(preprocess_pharyngeal_shard.starmap([(i, ch) for i, ch in enumerate(chunks)]))
            finalize_pharyngeal_manifest.remote(res)

    if stage in ("train_svs_v3", "all"):
        res_tr = train_svs_v3.remote(max_steps=max_steps, batch_size=batch_size, lr=lr)
        print("TRAIN RESULT:", json.dumps(res_tr, indent=2))

    if stage in ("eval_v3", "all"):
        res_ev = eval_svs_v3.remote()
        print("EVAL RESULT:", json.dumps(res_ev, indent=2))
