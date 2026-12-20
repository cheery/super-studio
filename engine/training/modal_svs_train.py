#!/usr/bin/env python3
"""Standalone Modal.com Trainer for Super Studio's ~78.9M Finnish Flow-Matching SVS (`WRK-006`).

Trains `engine/svs_model.py:FinnishSVSModel` on `daw-instrument-vol`:
  - `/vol/aligned/finnish_vocal_hq`       (6,915 clips, 16.33 h native Finnish speech, `mode=0`)
  - `/vol/aligned/finnish_distill_stage5` (1,129 clips,  3.25 h 48 kHz Finnish singing, `mode=1`)

Vocoder: frozen pretrained `nvidia/bigvgan_v2_44khz_128band_512x` (`44.1 kHz`, `128` Slaney mels, `512` hop).

Usage:
  1. End-to-end smoke test (~2 min on L40S, ~$0.08 — caches 80 clips, verifies BigVGAN mel parity,
     trains 200 steps, renders BigVGAN-v2 eval FLACs + Whisper CER + FCPE pitch):
       modal run engine/training/modal_svs_train.py --smoke
  2. Full mel/feature pre-cache (~3-4 min on L4, ~$0.05):
       modal run engine/training/modal_svs_train.py --stage preprocess
  3. Full training (e.g. 40,000 steps ~2.2 hrs on L40S ~$4.40; resumable via `--resume`):
       modal run engine/training/modal_svs_train.py --stage train --max-steps 40000
  4. Download best checkpoint + eval audio locally:
       modal volume get daw-instrument-vol runs/finnish_svs_v1/best/model.pt ./models/finnish_svs_v1.pt
       modal volume get daw-instrument-vol runs/finnish_svs_v1/eval_audio ./eval_svs_v1
"""
from __future__ import annotations

import copy
import json
import math
import random
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-finnish-svs"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
BIGVGAN_ROOT = "/opt/BigVGAN"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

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
    .add_local_dir("engine", remote_path="/app/engine")
)


def _load_bigvgan(device: Any) -> Any:
    import bigvgan  # type: ignore

    from engine.svs_planner import SVS_VOCODER_REPO

    voc = bigvgan.BigVGAN.from_pretrained(SVS_VOCODER_REPO, use_cuda_kernel=False)
    voc.remove_weight_norm()
    return voc.eval().to(device)


# ---------------------------------------------------------------------------
# Stage 1: Fast Pre-Caching of BigVGAN-v2 128-Mels + Aligned 86.13 Hz Features
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=32768, timeout=3600)
def preprocess_svs_features(
    cache_name: str = "fi_svs_v1",
    limit_speech: int = 0,
    limit_sing: int = 0,
    shard_size: int = 1000,
    seed: int = 606,
    force: bool = False,
) -> dict[str, Any]:
    """Precompute 44.1 kHz BigVGAN-v2 128-mels + exact 86.13 Hz IPA/F0/RMS tensors into sharded `.pt` files."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio

    from engine.svs_model import build_slaney_mel_basis, extract_bigvgan_mel
    from engine.svs_planner import (
        SVS_N_FFT,
        SVS_SAMPLE_RATE,
        SVS_WIN_SIZE,
        f0_hz_to_log2_norm,
        rasterize_aligned_clip,
    )

    t0 = time.time()
    out_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    manifest_out = out_root / "cache_manifest.json"
    if manifest_out.is_file() and not force:
        existing = json.loads(manifest_out.read_text(encoding="utf-8"))
        print(f"[preprocess_svs] Cache {cache_name!r} already ready ({existing.get('total_clips')} clips), skipping.", flush=True)
        return existing

    out_root.mkdir(parents=True, exist_ok=True)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device, dtype=torch.float32)

    # Verify BigVGAN official mel_spectrogram parity once upfront!
    mel_parity_max_diff = -1.0
    try:
        from meldataset import mel_spectrogram as nv_mel_spec  # type: ignore

        probe = torch.randn(1, SVS_SAMPLE_RATE, device=device) * 0.25
        ours = extract_bigvgan_mel(probe, mel_basis=mel_basis, hann_window=hann_win)  # [1, T, 128]
        theirs = nv_mel_spec(probe, SVS_N_FFT, 128, SVS_SAMPLE_RATE, 512, SVS_WIN_SIZE, 0, 22050, center=False).transpose(1, 2)
        n_m = min(ours.shape[1], theirs.shape[1])
        mel_parity_max_diff = float((ours[:, :n_m] - theirs[:, :n_m]).abs().max().item())
        print(f"[preprocess_svs] BigVGAN-v2 mel parity max_abs_diff = {mel_parity_max_diff:.6f}", flush=True)
    except Exception as exc:
        print(f"[preprocess_svs] Note: skipped nv_mel_spec parity check ({exc})", flush=True)

    speech_root = Path(VOL_MOUNT) / "aligned" / "finnish_vocal_hq"
    sing_root = Path(VOL_MOUNT) / "aligned" / "finnish_distill_stage5"

    raw_jobs: list[tuple[dict[str, Any], Path, int]] = []  # (rec, corpus_root, mode_id)

    def _collect(root: Path, mode_id: int, cap: int) -> int:
        mp = root / "manifest.jsonl"
        if not mp.is_file():
            raise RuntimeError(f"Missing aligned manifest: {mp}")
        n_added = 0
        for ln in mp.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            rec = json.loads(ln)
            q = rec.get("quality") or {}
            if not q.get("ok"):
                continue
            if not rec.get("phonemes") or not rec.get("wav_path"):
                continue
            raw_jobs.append((rec, root, mode_id))
            n_added += 1
            if cap > 0 and n_added >= cap:
                break
        return n_added

    n_sp = _collect(speech_root, mode_id=0, cap=limit_speech)
    n_sg = _collect(sing_root, mode_id=1, cap=limit_sing)
    print(f"[preprocess_svs] Collected {n_sp} speech + {n_sg} singing clips -> caching to {out_root}", flush=True)

    # Speaker-aware 95/5 train/val split (ensures every persona + multi-clip speaker has disjoint val clips)
    rng = random.Random(seed)
    by_spk: dict[str, list[int]] = {}
    for idx, (rec, _, _) in enumerate(raw_jobs):
        spk = str(rec.get("speaker_id") or "unknown")
        by_spk.setdefault(spk, []).append(idx)

    val_indices: set[int] = set()
    for spk, idxs in sorted(by_spk.items()):
        shuffled = list(idxs)
        rng.shuffle(shuffled)
        if len(shuffled) >= 8:
            n_v = max(1, int(round(len(shuffled) * 0.05)))
            val_indices.update(shuffled[:n_v])

    npz_cache: dict[str, Any] = {}

    def _load_f0_rms(corpus_root: Path, rec: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
        shard_rel = str(rec.get("f0_shard", ""))
        shard_p = corpus_root / shard_rel
        key_p = str(shard_p)
        if key_p not in npz_cache:
            if len(npz_cache) >= 8:
                npz_cache.clear()
            npz_cache[key_p] = dict(np.load(str(shard_p)))
        bundle = npz_cache[key_p]
        cid = str(rec["id"])
        return bundle[f"{cid}__f0"], bundle[f"{cid}__rms"]

    resamplers: dict[int, Any] = {}
    shards_meta: list[str] = []
    cur_items: list[dict[str, Any]] = []
    shard_idx = 0

    mel_sum = 0.0
    mel_sq_sum = 0.0
    mel_count = 0
    total_ok = 0
    total_err = 0
    n_train = 0
    n_val = 0

    def _flush_shard() -> None:
        nonlocal shard_idx, cur_items
        if not cur_items:
            return
        sp = out_root / f"shard_{shard_idx:03d}.pt"
        tmp = sp.with_suffix(".tmp.pt")
        torch.save(cur_items, tmp)
        tmp.replace(sp)
        shards_meta.append(sp.name)
        print(f"[preprocess_svs] Wrote {sp.name} ({len(cur_items)} items)", flush=True)
        cur_items = []
        shard_idx += 1
        vol.commit()

    for global_i, (rec, c_root, mode_id) in enumerate(raw_jobs):
        try:
            wav_p = Path(str(rec["wav_path"]))
            if not wav_p.is_file():
                total_err += 1
                continue
            arr, sr = sf.read(str(wav_p), dtype="float32", always_2d=False)
            mono = (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32)
            dur_sec = float(len(mono)) / float(max(1, sr))
            if dur_sec < 1.2:
                total_err += 1
                continue

            # Gentle loudness normalization so speech & distilled singing share consistent studio headroom
            pk = float(np.max(np.abs(mono))) + 1e-9
            if pk > 0.95:
                mono = mono * (0.92 / pk)
            elif pk < 0.15:
                mono = mono * min(4.0, 0.50 / pk)

            wav_t = torch.from_numpy(mono).unsqueeze(0).to(device)
            if sr != SVS_SAMPLE_RATE:
                if sr not in resamplers:
                    resamplers[sr] = torchaudio.transforms.Resample(orig_freq=sr, new_freq=SVS_SAMPLE_RATE).to(device)
                wav_44k = resamplers[sr](wav_t).clamp(-1.0, 1.0)
            else:
                wav_44k = wav_t.clamp(-1.0, 1.0)

            with torch.inference_mode():
                mel = extract_bigvgan_mel(wav_44k, mel_basis=mel_basis, hann_window=hann_win).squeeze(0)  # [T, 128]
            T = int(mel.shape[0])
            if T < 32:
                total_err += 1
                continue

            f0_100, rms_100 = _load_f0_rms(c_root, rec)
            feats = rasterize_aligned_clip(
                rec["phonemes"],
                dur_sec,
                f0_hz=f0_100,
                rms=rms_100,
                f0_hop_sec=float(rec.get("f0_hop_sec", 0.010)),
                target_frames=T,
            )
            log2_f0, uv = f0_hz_to_log2_norm(feats.f0_hz)

            mel_f32 = mel.float()
            mel_sum += float(mel_f32.sum().item())
            mel_sq_sum += float(mel_f32.pow(2).sum().item())
            mel_count += T * 128

            split = "val" if global_i in val_indices else "train"
            if split == "val":
                n_val += 1
            else:
                n_train += 1

            q = rec.get("quality") or {}
            tier = str(q.get("tier", "speech")) if mode_id == 1 else "speech"

            cur_items.append(
                {
                    "id": str(rec["id"]),
                    "split": split,
                    "mode_id": int(mode_id),
                    "tier": tier,
                    "source": str(rec.get("source", "unknown")),
                    "speaker_id": str(rec.get("speaker_id", "unknown")),
                    "gender": str(rec.get("gender", "unknown")),
                    "n_frames": T,
                    "mel": mel.to(torch.float16).cpu(),
                    "ph_ids": torch.from_numpy(feats.ph_ids.astype(np.uint8)),
                    "ph_rel_pos": torch.from_numpy(feats.ph_rel_pos).to(torch.float16),
                    "ph_log_dur": torch.from_numpy(feats.ph_log_dur).to(torch.float16),
                    "log2_f0_norm": torch.from_numpy(log2_f0).to(torch.float16),
                    "uv_mask": torch.from_numpy((uv > 0.5).astype(np.uint8)),
                    "energy": torch.from_numpy(feats.energy).to(torch.float16),
                }
            )
            total_ok += 1
            if len(cur_items) >= shard_size:
                _flush_shard()
        except Exception:
            total_err += 1

    _flush_shard()

    mel_mean = mel_sum / float(max(1, mel_count))
    mel_var = max(1e-4, (mel_sq_sum / float(max(1, mel_count))) - mel_mean * mel_mean)
    mel_std = math.sqrt(mel_var)

    summary = {
        "cache_name": cache_name,
        "cache_dir": str(out_root),
        "shards": shards_meta,
        "total_clips": total_ok,
        "train_clips": n_train,
        "val_clips": n_val,
        "errors": total_err,
        "speech_clips": n_sp,
        "sing_clips": n_sg,
        "mel_mean": round(mel_mean, 5),
        "mel_std": round(mel_std, 5),
        "mel_parity_max_diff": round(mel_parity_max_diff, 6),
        "elapsed_sec": round(time.time() - t0, 2),
    }
    manifest_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[preprocess_svs] Done: {json.dumps(summary)}", flush=True)
    return summary


# ---------------------------------------------------------------------------
# Stage 2: Finnish Singing Benchmarks (Musta Joulu + Katkarapukonsertto + piano.daw)
# ---------------------------------------------------------------------------


def _build_svs_benchmarks() -> list[dict[str, Any]]:
    """Fixed 1:1 syllable-aligned Finnish singing evaluation benchmarks (Spec 009 SVS-5)."""
    from engine.training.distill import PERSONA_BY_ID, format_finnish_singing_lines, generate_singable_melody

    specs = [
        (
            "musta_joulu_baritone",
            "fi_baritone_pop",
            "Mustaa joulua! Tähti kuusen latvassa, sähköpalon vaara, ulkona vain pelkkää räntää.",
            9101,
        ),
        (
            "katkarapu_soprano",
            "fi_soprano_clear",
            "Katkarapukonsertto yöhön kaikuu jäässä, kuoriäyriäinen laulaa tähden päässä.",
            9102,
        ),
        (
            "kaunis_yö_alto",
            "fi_alto_pop",
            "Olen kaunis ja vahva ja laulan tämän yön yli, hiljainen huone soi kirkkaasti.",
            9103,
        ),
    ]
    out: list[dict[str, Any]] = []
    for key, pid, text, seed in specs:
        fmt = format_finnish_singing_lines(text, min_syllables=8, max_syllables=36)
        assert fmt is not None, f"Benchmark text failed formatting: {text}"
        lyrics, lines = fmt
        persona = PERSONA_BY_ID[pid]
        notes, bpm, keyscale, _, dur_sec = generate_singable_melody(lines, persona, seed=seed, max_duration_sec=14.0)
        out.append(
            {
                "key": key,
                "persona_id": pid,
                "text": text,
                "lyrics": lyrics,
                "notes": notes,
                "bpm": bpm,
                "keyscale": keyscale,
                "duration_sec": dur_sec,
                "seed": seed,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Stage 3: High-Throughput OT-CFM Training on L40S
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L40S", cpu=4, memory=49152, timeout=21600)
def train_svs(
    run_name: str = "finnish_svs_v1",
    cache_name: str = "fi_svs_v1",
    max_steps: int = 40000,
    batch_size: int = 32,
    crop_frames: int = 512,
    ref_min_frames: int = 172,
    ref_max_frames: int = 344,
    lr: float = 3.0e-4,
    min_lr: float = 2.0e-5,
    warmup_steps: int = 1500,
    singing_ratio: float = 0.45,
    ema_decay: float = 0.999,
    eval_every: int = 5000,
    log_every: int = 200,
    resume: bool = True,
    seed: int = 606,
) -> dict[str, Any]:
    """Train ~78.9M `FinnishSVSModel` with OT-CFM, EMA, BigVGAN-v2 eval, Whisper CER & FCPE pitch."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio
    from torchfcpe import spawn_bundled_infer_model
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline as hf_pipeline

    from engine import compute_finnish_cer
    from engine.svs_model import FinnishSVSConfig, FinnishSVSModel
    from engine.svs_planner import SVS_SAMPLE_RATE, f0_hz_to_log2_norm, plan_phrase_frames
    from engine.training.distill import compute_finnish_cer_nospace, measure_fcpe_note_fidelity

    torch.manual_seed(seed)
    random.seed(seed)
    np.random.seed(seed)
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    cache_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    c_manifest = json.loads((cache_root / "cache_manifest.json").read_text(encoding="utf-8"))
    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    eval_dir = run_dir / "eval_audio"
    eval_dir.mkdir(parents=True, exist_ok=True)

    # Load all cached shards straight into RAM (~1.5 GB total -> 0 disk I/O during training!)
    t_load = time.time()
    train_speech: list[dict[str, Any]] = []
    train_sing: list[dict[str, Any]] = []
    train_sing_weights: list[float] = []
    val_items: list[dict[str, Any]] = []
    by_speaker_train: dict[str, list[dict[str, Any]]] = {}
    ref_by_persona: dict[str, torch.Tensor] = {}

    tier_w_map = {"strict_gold": 2.0, "gold": 1.5, "silver": 0.8}
    for s_name in c_manifest["shards"]:
        items = torch.load(cache_root / s_name, map_location="cpu", weights_only=False)
        for it in items:
            spk = str(it["speaker_id"])
            if it["split"] == "val":
                val_items.append(it)
            else:
                by_speaker_train.setdefault(spk, []).append(it)
                if int(it["mode_id"]) == 1:
                    train_sing.append(it)
                    train_sing_weights.append(tier_w_map.get(str(it.get("tier", "silver")), 1.0))
                else:
                    train_speech.append(it)
            if int(it["mode_id"]) == 1 and spk not in ref_by_persona and int(it["n_frames"]) >= 250:
                ref_by_persona[spk] = it["mel"][:300].float()

    # Fallback ref mel if smoke cache didn't hit a specific persona
    fallback_ref = next(iter(ref_by_persona.values()), train_speech[0]["mel"][:250].float() if train_speech else torch.zeros(250, 128))
    print(
        f"[train_svs] Loaded {len(train_speech)} train speech + {len(train_sing)} train singing + "
        f"{len(val_items)} val in {time.time() - t_load:.1f}s (mel_mean={c_manifest['mel_mean']}, mel_std={c_manifest['mel_std']})",
        flush=True,
    )

    cfg = FinnishSVSConfig(
        mel_mean=float(c_manifest["mel_mean"]),
        mel_std=float(c_manifest["mel_std"]),
    )
    model = FinnishSVSModel(cfg).to(device)
    ema_model = copy.deepcopy(model).eval()
    ema_model.requires_grad_(False)
    n_params = model.count_parameters()
    print(f"[train_svs] Initialized FinnishSVSModel ({n_params:,} params) on {device} ({dtype})", flush=True)

    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, betas=(0.9, 0.95), weight_decay=0.01)

    def _lr_for_step(step: int) -> float:
        if step < warmup_steps:
            return lr * float(step + 1) / float(max(1, warmup_steps))
        prog = min(1.0, float(step - warmup_steps) / float(max(1, max_steps - warmup_steps)))
        return min_lr + 0.5 * (lr - min_lr) * (1.0 + math.cos(math.pi * prog))

    start_step = 0
    best_score = -1e9
    best_step = 0
    eval_history: dict[str, Any] = {}
    loss_log: list[dict[str, Any]] = []

    latest_ckpt = run_dir / "latest.pt"
    if resume and latest_ckpt.is_file():
        ck = torch.load(latest_ckpt, map_location="cpu", weights_only=False)
        model.load_state_dict(ck["model"])
        ema_model.load_state_dict(ck["ema_model"])
        optimizer.load_state_dict(ck["optimizer"])
        start_step = int(ck.get("step", 0))
        best_score = float(ck.get("best_score", -1e9))
        best_step = int(ck.get("best_step", 0))
        eval_history = dict(ck.get("eval_history", {}))
        loss_log = list(ck.get("loss_log", []))
        print(f"[train_svs] Resumed from {latest_ckpt} at step {start_step} (best_step={best_step})", flush=True)

    # Precompute cumulative weights for fast singing sampling
    sing_cum_w = np.cumsum(train_sing_weights, dtype=np.float64)
    if len(sing_cum_w) > 0:
        sing_cum_w /= sing_cum_w[-1]

    rng_batch = random.Random(seed + start_step)

    def _sample_disjoint_ref(item: dict[str, Any], target_s: int, target_e: int) -> torch.Tensor | None:
        spk = str(item["speaker_id"])
        pool = by_speaker_train.get(spk, [])
        others = [x for x in pool if x["id"] != item["id"]]
        if others:
            r_it = rng_batch.choice(others)
            rm = r_it["mel"]
            T_r = int(rm.shape[0])
            want = min(T_r, rng_batch.randint(ref_min_frames, ref_max_frames))
            s0 = rng_batch.randint(0, max(0, T_r - want))
            return rm[s0 : s0 + want]
        # Disjoint crop inside same utterance with >= 43 frames (~0.5s) guard gap
        T_self = int(item["n_frames"])
        guard = 43
        cands: list[tuple[int, int]] = []
        if target_s - guard >= ref_min_frames:
            cands.append((0, target_s - guard))
        if T_self - (target_e + guard) >= ref_min_frames:
            cands.append((target_e + guard, T_self))
        if not cands:
            return None
        lo, hi = rng_batch.choice(cands)
        want = min(hi - lo, rng_batch.randint(ref_min_frames, ref_max_frames))
        s0 = rng_batch.randint(lo, max(lo, hi - want))
        return item["mel"][s0 : s0 + want]

    def _make_batch(items_list: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        B = len(items_list)
        crops: list[tuple[dict[str, Any], int, int, torch.Tensor | None]] = []
        max_T = 0
        max_R = 0
        for it in items_list:
            T_full = int(it["n_frames"])
            if T_full > crop_frames:
                s0 = rng_batch.randint(0, T_full - crop_frames)
                s1 = s0 + crop_frames
            else:
                s0, s1 = 0, T_full
            ref_m = _sample_disjoint_ref(it, s0, s1)
            max_T = max(max_T, s1 - s0)
            if ref_m is not None:
                max_R = max(max_R, int(ref_m.shape[0]))
            crops.append((it, s0, s1, ref_m))

        max_R = max(max_R, 16)
        mel_b = torch.full((B, max_T, 128), float(cfg.mel_mean), dtype=torch.float32)
        ph_b = torch.zeros((B, max_T), dtype=torch.long)
        pos_b = torch.zeros((B, max_T), dtype=torch.float32)
        ldur_b = torch.zeros((B, max_T), dtype=torch.float32)
        f0_b = torch.zeros((B, max_T), dtype=torch.float32)
        uv_b = torch.zeros((B, max_T), dtype=torch.float32)
        eng_b = torch.zeros((B, max_T), dtype=torch.float32)
        fmask_b = torch.zeros((B, max_T), dtype=torch.float32)
        mode_b = torch.zeros((B,), dtype=torch.long)
        ref_b = torch.full((B, max_R, 128), float(cfg.mel_mean), dtype=torch.float32)
        rmask_b = torch.zeros((B, max_R), dtype=torch.float32)

        for i, (it, s0, s1, ref_m) in enumerate(crops):
            L = s1 - s0
            mel_b[i, :L] = it["mel"][s0:s1].float()
            ph_b[i, :L] = it["ph_ids"][s0:s1].long()
            pos_b[i, :L] = it["ph_rel_pos"][s0:s1].float()
            ldur_b[i, :L] = it["ph_log_dur"][s0:s1].float()
            f0_b[i, :L] = it["log2_f0_norm"][s0:s1].float()
            uv_b[i, :L] = it["uv_mask"][s0:s1].float()
            eng_b[i, :L] = it["energy"][s0:s1].float()
            fmask_b[i, :L] = 1.0
            mode_b[i] = int(it["mode_id"])
            if ref_m is not None:
                R = int(ref_m.shape[0])
                ref_b[i, :R] = ref_m.float()
                rmask_b[i, :R] = 1.0

        return {
            "target_mel": mel_b.to(device, non_blocking=True),
            "ph_ids": ph_b.to(device, non_blocking=True),
            "ph_rel_pos": pos_b.to(device, non_blocking=True),
            "ph_log_dur": ldur_b.to(device, non_blocking=True),
            "log2_f0_norm": f0_b.to(device, non_blocking=True),
            "uv_mask": uv_b.to(device, non_blocking=True),
            "energy": eng_b.to(device, non_blocking=True),
            "mode_id": mode_b.to(device, non_blocking=True),
            "frame_mask": fmask_b.to(device, non_blocking=True),
            "ref_mel": ref_b.to(device, non_blocking=True),
            "ref_mask": rmask_b.to(device, non_blocking=True),
        }

    def _sample_train_batch() -> dict[str, torch.Tensor]:
        chosen: list[dict[str, Any]] = []
        for _ in range(batch_size):
            use_sing = bool(train_sing) and (not train_speech or rng_batch.random() < singing_ratio)
            if use_sing:
                u = rng_batch.random()
                idx_s = int(np.searchsorted(sing_cum_w, u))
                idx_s = min(len(train_sing) - 1, idx_s)
                chosen.append(train_sing[idx_s])
            else:
                chosen.append(rng_batch.choice(train_speech))
        return _make_batch(chosen)

    # Lazy-loaded eval tools (BigVGAN-v2 + Whisper-large-v3-turbo + torchfcpe)
    eval_tools: dict[str, Any] = {}
    benchmarks = _build_svs_benchmarks()

    def _ensure_eval_tools() -> None:
        if eval_tools:
            return
        eval_tools["vocoder"] = _load_bigvgan(device)
        eval_tools["fcpe"] = spawn_bundled_infer_model(device=str(device))
        eval_tools["resampler_44_to_16"] = torchaudio.transforms.Resample(SVS_SAMPLE_RATE, 16000).to(device)
        w_id = "openai/whisper-large-v3-turbo"
        w_model = AutoModelForSpeechSeq2Seq.from_pretrained(w_id, torch_dtype=torch.float16, low_cpu_mem_usage=True).to(device)
        w_proc = AutoProcessor.from_pretrained(w_id)
        eval_tools["whisper"] = hf_pipeline(
            "automatic-speech-recognition",
            model=w_model,
            tokenizer=w_proc.tokenizer,
            feature_extractor=w_proc.feature_extractor,
            torch_dtype=torch.float16,
            device=0,
        )

    @torch.inference_mode()
    def _run_eval(step: int, eval_model: FinnishSVSModel) -> dict[str, Any]:
        _ensure_eval_tools()
        eval_model.eval()

        # 1. Held-out validation loss (fixed subset up to 128 items)
        val_losses: list[float] = []
        if val_items:
            sub_val = val_items[:128]
            for i in range(0, len(sub_val), min(batch_size, 16)):
                vb = _make_batch(sub_val[i : i + min(batch_size, 16)])
                with torch.autocast(device_type="cuda", dtype=dtype):
                    vout = eval_model.compute_cfm_loss(**vb, cfg_drop_prob=0.0, energy_drop_prob=0.0)
                val_losses.append(float(vout["loss"].item()))

        # 2. Render fixed Finnish singing benchmarks -> BigVGAN-v2 -> Whisper CER + FCPE pitch
        voc = eval_tools["vocoder"]
        fcpe = eval_tools["fcpe"]
        resamp = eval_tools["resampler_44_to_16"]
        whisper = eval_tools["whisper"]

        bench_results: dict[str, Any] = {}
        cers: list[float] = []
        octs: list[float] = []
        w1s: list[float] = []

        for b in benchmarks:
            t_b0 = time.time()
            plan = plan_phrase_frames(b["notes"], b["lyrics"], b["duration_sec"], bpm=b["bpm"])
            log2_f0, uv = f0_hz_to_log2_norm(plan.f0_hz)
            ref_m = ref_by_persona.get(b["persona_id"], fallback_ref).unsqueeze(0).to(device)

            with torch.autocast(device_type="cuda", dtype=dtype):
                mel_pred = eval_model.sample_mel(
                    ph_ids=torch.from_numpy(plan.ph_ids).unsqueeze(0).to(device),
                    ph_rel_pos=torch.from_numpy(plan.ph_rel_pos).unsqueeze(0).to(device),
                    ph_log_dur=torch.from_numpy(plan.ph_log_dur).unsqueeze(0).to(device),
                    log2_f0_norm=torch.from_numpy(log2_f0).unsqueeze(0).to(device),
                    uv_mask=torch.from_numpy(uv).unsqueeze(0).to(device),
                    energy=None,
                    mode_id=torch.tensor([1], device=device, dtype=torch.long),
                    ref_mel=ref_m,
                    steps=20,
                    guidance_scale=2.0,
                    solver="midpoint",
                    seed=int(b["seed"]),
                )  # [1, T, 128] float32

            wav_44k = voc(mel_pred.transpose(1, 2)).squeeze(0).squeeze(0).float()  # [N]
            render_sec = round(time.time() - t_b0, 3)
            wav_np = wav_44k.detach().cpu().numpy().astype(np.float32)
            pk = float(np.max(np.abs(wav_np))) + 1e-9
            if pk > 0.95:
                wav_np = wav_np * (0.92 / pk)
            out_flac = eval_dir / f"step_{step:06d}_{b['key']}.flac"
            sf.write(str(out_flac), wav_np, SVS_SAMPLE_RATE, subtype="PCM_24")

            # Whisper CER + FCPE pitch fidelity
            wav_16k = resamp(wav_44k.unsqueeze(0)).clamp(-1.0, 1.0)
            w_out = whisper(
                {"array": wav_16k.squeeze(0).cpu().numpy().astype(np.float32), "sampling_rate": 16000},
                generate_kwargs={"language": "finnish", "task": "transcribe", "max_new_tokens": 160},
            )
            hyp = str(w_out.get("text", "")).strip()
            cer_raw = float(compute_finnish_cer(b["lyrics"], hyp)["cer"])
            cer_ns = compute_finnish_cer_nospace(b["lyrics"], hyp)
            cer = min(cer_raw, cer_ns)

            n_f0 = max(1, int(round(b["duration_sec"] / 0.010)))
            f0_t = fcpe.infer(
                wav_16k.unsqueeze(-1),
                sr=16000,
                decoder_mode="local_argmax",
                threshold=0.006,
                f0_min=50.0,
                f0_max=1100.0,
                interp_uv=False,
                output_interp_target_length=n_f0,
            )
            f0_np = f0_t.reshape(-1).detach().cpu().numpy().astype(np.float32)
            pf = measure_fcpe_note_fidelity(b["notes"], f0_np.tolist(), hop_sec=0.010)

            cers.append(cer)
            octs.append(float(pf["fcpe_oct_fold"]))
            w1s.append(float(pf["fcpe_within_1st"]))
            bench_results[b["key"]] = {
                "file": out_flac.name,
                "render_sec": render_sec,
                "cer": cer,
                "whisper_fi": hyp,
                "fcpe_oct_fold": float(pf["fcpe_oct_fold"]),
                "fcpe_within_1st": float(pf["fcpe_within_1st"]),
            }

        mean_cer = round(sum(cers) / float(max(1, len(cers))), 4)
        mean_oct = round(sum(octs) / float(max(1, len(octs))), 4)
        mean_w1 = round(sum(w1s) / float(max(1, len(w1s))), 4)
        val_loss = round(sum(val_losses) / float(max(1, len(val_losses))), 5) if val_losses else 0.0
        # Composite quality score (higher = better: low CER + high pitch fidelity)
        composite = round(mean_oct + 0.5 * mean_w1 - 2.0 * mean_cer, 4)

        return {
            "step": step,
            "val_loss": val_loss,
            "mean_cer": mean_cer,
            "mean_oct_fold": mean_oct,
            "mean_within_1st": mean_w1,
            "composite_score": composite,
            "benchmarks": bench_results,
        }

    def _save_export(dst: Path, target_model: FinnishSVSModel, step: int, metrics: dict[str, Any]) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".tmp.pt")
        torch.save(
            {
                "format": "super-studio-finnish-svs-v1",
                "config": cfg.to_dict(),
                "step": step,
                "metrics": metrics,
                "state_dict": {k: v.detach().cpu() for k, v in target_model.state_dict().items()},
            },
            tmp,
        )
        tmp.replace(dst)

    def _save_latest(step: int) -> None:
        tmp = latest_ckpt.with_suffix(".tmp.pt")
        torch.save(
            {
                "step": step,
                "config": cfg.to_dict(),
                "model": model.state_dict(),
                "ema_model": ema_model.state_dict(),
                "optimizer": optimizer.state_dict(),
                "best_score": best_score,
                "best_step": best_step,
                "eval_history": eval_history,
                "loss_log": loss_log[-500:],
            },
            tmp,
        )
        tmp.replace(latest_ckpt)

    # Main OT-CFM training loop
    model.train()
    t_window = time.time()
    acc_loss = 0.0
    acc_l1 = 0.0
    acc_mse = 0.0
    acc_n = 0

    for step in range(start_step + 1, max_steps + 1):
        cur_lr = _lr_for_step(step - 1)
        for pg in optimizer.param_groups:
            pg["lr"] = cur_lr

        batch = _sample_train_batch()
        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device_type="cuda", dtype=dtype):
            out = model.compute_cfm_loss(**batch)
            loss = out["loss"]
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()

        # EMA update (fast ramp during first 500 steps so early evals are also clean)
        eff_decay = min(ema_decay, float(1 + step) / float(10 + step))
        with torch.no_grad():
            for p_ema, p_cur in zip(ema_model.parameters(), model.parameters()):
                p_ema.mul_(eff_decay).add_(p_cur, alpha=1.0 - eff_decay)

        acc_loss += float(loss.item())
        acc_l1 += float(out["l1_loss"].item())
        acc_mse += float(out["mse_loss"].item())
        acc_n += 1

        if step % log_every == 0 or step == max_steps:
            dt = max(1e-3, time.time() - t_window)
            sps = acc_n / dt
            entry = {
                "step": step,
                "loss": round(acc_loss / acc_n, 5),
                "l1": round(acc_l1 / acc_n, 5),
                "mse": round(acc_mse / acc_n, 5),
                "lr": round(cur_lr, 7),
                "steps_per_sec": round(sps, 2),
            }
            loss_log.append(entry)
            print(
                f"[step {step:06d}/{max_steps}] loss={entry['loss']:.4f} (l1={entry['l1']:.4f}, mse={entry['mse']:.4f}) "
                f"lr={entry['lr']:.2e} ({sps:.2f} steps/s)",
                flush=True,
            )
            acc_loss = acc_l1 = acc_mse = 0.0
            acc_n = 0
            t_window = time.time()

        if step % eval_every == 0 or step == max_steps:
            rep = _run_eval(step, ema_model)
            eval_history[f"step_{step:06d}"] = rep
            print(
                f"[eval step {step:06d}] val_loss={rep['val_loss']:.4f} cer={rep['mean_cer']:.4f} "
                f"oct={rep['mean_oct_fold']:.4f} w1={rep['mean_within_1st']:.4f} score={rep['composite_score']:.4f}",
                flush=True,
            )
            if rep["composite_score"] >= best_score:
                best_score = rep["composite_score"]
                best_step = step
                _save_export(run_dir / "best" / "model.pt", ema_model, step, rep)
            _save_export(run_dir / f"checkpoints" / f"step_{step:06d}.pt", ema_model, step, rep)
            _save_latest(step)
            summary = {
                "run_name": run_name,
                "cache_name": cache_name,
                "params": n_params,
                "step": step,
                "best_step": best_step,
                "best_score": best_score,
                "eval_history": eval_history,
                "last_losses": loss_log[-20:],
            }
            (run_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
            vol.commit()
            model.train()

    _save_export(run_dir / "final" / "model.pt", ema_model, max_steps, eval_history.get(f"step_{max_steps:06d}", {}))
    vol.commit()
    return json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=16384, timeout=1800)
def train_expression(
    run_name: str = "finnish_svs_v1",
    max_steps: int = 2500,
    batch_size: int = 32,
    lr: float = 5e-4,
    seed: int = 707,
) -> dict[str, Any]:
    """Train the ~1.2M `SingingExpressionPredictor` on our 1,129 aligned Finnish singing clips (~60-90s on L4)."""
    import numpy as np
    import torch

    from engine.svs_expression import PitchExpressionConfig, SingingExpressionPredictor
    from engine.svs_planner import SVS_HOP_SEC, f0_hz_to_log2_norm, midi_to_hz, rasterize_aligned_clip

    t0 = time.time()
    torch.manual_seed(seed)
    random.seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    sing_root = Path(VOL_MOUNT) / "aligned" / "finnish_distill_stage5"
    manifest_p = sing_root / "manifest.jsonl"
    if not manifest_p.is_file():
        raise FileNotFoundError(f"Missing distilled singing manifest: {manifest_p}")

    npz_cache: dict[str, Any] = {}
    samples: list[dict[str, torch.Tensor]] = []

    for ln in manifest_p.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        rec = json.loads(ln)
        if not (rec.get("quality") or {}).get("ok"):
            continue
        notes = (rec.get("distill") or {}).get("notes") or []
        phonemes = rec.get("phonemes") or []
        if not notes or not phonemes:
            continue

        shard_p = str(sing_root / str(rec.get("f0_shard", "")))
        if shard_p not in npz_cache:
            if len(npz_cache) >= 8:
                npz_cache.clear()
            npz_cache[shard_p] = dict(np.load(shard_p))
        cid = str(rec["id"])
        if f"{cid}__f0" not in npz_cache[shard_p]:
            continue
        f0_100 = npz_cache[shard_p][f"{cid}__f0"]
        dur_sec = float(rec["duration_sec"])
        feats = rasterize_aligned_clip(phonemes, dur_sec, f0_hz=f0_100, f0_hop_sec=float(rec.get("f0_hop_sec", 0.010)))
        T = feats.n_frames

        # Rasterize step-function MIDI guide notes onto the exact same 86.13 Hz grid
        note_midi = np.zeros(T, dtype=np.float32)
        for nt in notes:
            i0 = max(0, int(round(float(nt["start_sec"]) / SVS_HOP_SEC)))
            i1 = min(T, int(round(float(nt["end_sec"]) / SVS_HOP_SEC)))
            if i1 > i0:
                note_midi[i0:i1] = float(nt["pitch"])

        voiced = (feats.f0_hz > 45.0) & (note_midi > 0.0)
        if int(np.sum(voiced)) < 30:
            continue
        gt_midi = np.where(feats.f0_hz > 45.0, 69.0 + 12.0 * np.log2(np.maximum(feats.f0_hz, 45.0) / 440.0), 0.0).astype(np.float32)

        # Align octave if singer sang +/- 1 octave from guide MIDI
        med_diff = float(np.median(gt_midi[voiced] - note_midi[voiced]))
        oct_shift = 12.0 * round(med_diff / 12.0)
        adj_note_midi = np.where(note_midi > 0.0, note_midi + oct_shift, 0.0).astype(np.float32)

        delta = gt_midi - adj_note_midi
        valid_mask = voiced & (np.abs(delta) <= 2.5)
        if int(np.sum(valid_mask)) < 25:
            continue

        note_hz = np.where(adj_note_midi > 0.0, np.array([midi_to_hz(m) if m > 0 else 0.0 for m in adj_note_midi], dtype=np.float32), 0.0)
        note_log2, note_uv = f0_hz_to_log2_norm(note_hz)
        target_delta = np.clip(np.where(valid_mask, delta, 0.0), -1.5, 1.5).astype(np.float32)

        samples.append(
            {
                "ph_ids": torch.from_numpy(feats.ph_ids.astype(np.int64)),
                "ph_rel_pos": torch.from_numpy(feats.ph_rel_pos),
                "ph_log_dur": torch.from_numpy(feats.ph_log_dur),
                "note_log2_f0": torch.from_numpy(note_log2),
                "uv_mask": torch.from_numpy(note_uv),
                "target_delta": torch.from_numpy(target_delta),
                "valid_mask": torch.from_numpy(valid_mask.astype(np.float32)),
            }
        )

    random.shuffle(samples)
    n_val = max(16, int(round(len(samples) * 0.08)))
    val_s, tr_s = samples[:n_val], samples[n_val:]
    print(f"[train_expression] Prepared {len(tr_s)} train + {len(val_s)} val singing clips", flush=True)

    cfg = PitchExpressionConfig()
    model = SingingExpressionPredictor(cfg).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)

    def _collate(batch_items: list[dict[str, torch.Tensor]], max_len: int = 512) -> dict[str, torch.Tensor]:
        B = len(batch_items)
        crops = []
        max_T = 0
        for it in batch_items:
            T = int(it["ph_ids"].shape[0])
            s0 = random.randint(0, T - max_len) if T > max_len else 0
            s1 = min(T, s0 + max_len)
            max_T = max(max_T, s1 - s0)
            crops.append((it, s0, s1))
        out = {
            "ph_ids": torch.zeros((B, max_T), dtype=torch.long),
            "ph_rel_pos": torch.zeros((B, max_T)),
            "ph_log_dur": torch.zeros((B, max_T)),
            "note_log2_f0": torch.zeros((B, max_T)),
            "uv_mask": torch.zeros((B, max_T)),
            "target_delta": torch.zeros((B, max_T)),
            "valid_mask": torch.zeros((B, max_T)),
            "frame_mask": torch.zeros((B, max_T)),
        }
        for i, (it, s0, s1) in enumerate(crops):
            L = s1 - s0
            for k in ("ph_ids", "ph_rel_pos", "ph_log_dur", "note_log2_f0", "uv_mask", "target_delta", "valid_mask"):
                out[k][i, :L] = it[k][s0:s1]
            out["frame_mask"][i, :L] = 1.0
        return {k: v.to(device) for k, v in out.items()}

    model.train()
    for step in range(1, max_steps + 1):
        cur_lr = 2e-5 + 0.5 * (lr - 2e-5) * (1.0 + math.cos(math.pi * step / float(max_steps)))
        for pg in opt.param_groups:
            pg["lr"] = cur_lr
        b = _collate(random.choices(tr_s, k=batch_size))
        pred = model(b["ph_ids"], b["ph_rel_pos"], b["ph_log_dur"], b["note_log2_f0"], b["uv_mask"], b["frame_mask"])
        m = b["valid_mask"]
        l1 = ((pred - b["target_delta"]).abs() * m).sum() / (m.sum() + 1e-8)
        # Encourage smooth pitch trajectories (match 1st-order temporal derivative of real F0!)
        d_pred = pred[:, 1:] - pred[:, :-1]
        d_tgt = b["target_delta"][:, 1:] - b["target_delta"][:, :-1]
        m2 = m[:, 1:] * m[:, :-1]
        deriv_loss = ((d_pred - d_tgt).abs() * m2).sum() / (m2.sum() + 1e-8)
        loss = l1 + 0.5 * deriv_loss
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        if step % 500 == 0 or step == max_steps:
            print(f"[expr step {step:04d}/{max_steps}] loss={float(loss):.4f} (l1={float(l1):.4f} st)", flush=True)

    model.eval()
    with torch.inference_mode():
        vb = _collate(val_s, max_len=1024)
        vp = model(vb["ph_ids"], vb["ph_rel_pos"], vb["ph_log_dur"], vb["note_log2_f0"], vb["uv_mask"], vb["frame_mask"])
        vm = vb["valid_mask"]
        val_mae_st = float(((vp - vb["target_delta"]).abs() * vm).sum().item() / (vm.sum().item() + 1e-8))

    out_p = Path(VOL_MOUNT) / "runs" / run_name / "expression" / "model.pt"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "format": "super-studio-svs-expression-v1",
            "config": cfg.to_dict(),
            "params": model.count_parameters(),
            "val_mae_semitones": round(val_mae_st, 4),
            "state_dict": {k: v.detach().cpu() for k, v in model.state_dict().items()},
        },
        out_p,
    )
    vol.commit()
    return {
        "checkpoint": str(out_p),
        "params": model.count_parameters(),
        "train_clips": len(tr_s),
        "val_clips": len(val_s),
        "val_mae_semitones": round(val_mae_st, 4),
        "elapsed_sec": round(time.time() - t0, 2),
    }


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=16384, timeout=900)
def eval_checkpoint(
    run_name: str = "finnish_svs_v1",
    cache_name: str = "fi_svs_v1",
    ckpt_step: int = 20000,
    guidance_scale: float = 2.0,
    steps: int = 20,
    expression_mode: str = "humanize",
    humanize: float = 0.65,
    tag: str = "humanize_20k",
) -> dict[str, Any]:
    """Re-evaluate an existing saved checkpoint with the latest local `svs_planner.py` + held-out GT singing check."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio
    from torchfcpe import spawn_bundled_infer_model
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline as hf_pipeline

    from engine import compute_finnish_cer
    from engine.svs_model import FinnishSVSConfig, FinnishSVSModel
    from engine.svs_planner import SVS_SAMPLE_RATE, f0_hz_to_log2_norm, plan_phrase_frames
    from engine.training.distill import compute_finnish_cer_nospace, measure_fcpe_note_fidelity

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    ckpt_p = run_dir / "checkpoints" / f"step_{ckpt_step:06d}.pt" if ckpt_step > 0 else run_dir / "best" / "model.pt"
    if not ckpt_p.is_file():
        raise FileNotFoundError(f"Checkpoint not found: {ckpt_p}")

    ck = torch.load(ckpt_p, map_location="cpu", weights_only=False)
    cfg = FinnishSVSConfig.from_dict(ck["config"])
    model = FinnishSVSModel(cfg).to(device).eval()
    model.load_state_dict(ck["state_dict"], strict=True)

    # Load persona reference mels + 1 held-out singing val clip from cache
    cache_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    c_manifest = json.loads((cache_root / "cache_manifest.json").read_text(encoding="utf-8"))
    ref_by_persona: dict[str, torch.Tensor] = {}
    gt_val_sing: dict[str, Any] | None = None
    for s_name in c_manifest["shards"]:
        items = torch.load(cache_root / s_name, map_location="cpu", weights_only=False)
        for it in items:
            if int(it["mode_id"]) == 1:
                spk = str(it["speaker_id"])
                if it["split"] == "train" and spk not in ref_by_persona and int(it["n_frames"]) >= 250:
                    ref_by_persona[spk] = it["mel"][:300].float()
                if it["split"] == "val" and gt_val_sing is None and str(it.get("tier")) in ("strict_gold", "gold"):
                    gt_val_sing = it
        if len(ref_by_persona) >= 8 and gt_val_sing is not None:
            break
    fallback_ref = next(iter(ref_by_persona.values()))

    voc = _load_bigvgan(device)
    fcpe = spawn_bundled_infer_model(device=str(device))
    resamp = torchaudio.transforms.Resample(SVS_SAMPLE_RATE, 16000).to(device)
    w_id = "openai/whisper-large-v3-turbo"
    w_model = AutoModelForSpeechSeq2Seq.from_pretrained(w_id, torch_dtype=torch.float16, low_cpu_mem_usage=True).to(device)
    w_proc = AutoProcessor.from_pretrained(w_id)
    whisper = hf_pipeline(
        "automatic-speech-recognition",
        model=w_model,
        tokenizer=w_proc.tokenizer,
        feature_extractor=w_proc.feature_extractor,
        torch_dtype=torch.float16,
        device=0,
    )

    out_dir = run_dir / f"eval_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    benchmarks = _build_svs_benchmarks()

    # Optional learned pitch-expression predictor (Option 2)
    expr_model = None
    if expression_mode == "learned":
        expr_p = run_dir / "expression" / "model.pt"
        if expr_p.is_file():
            from engine.svs_expression import PitchExpressionConfig, SingingExpressionPredictor

            eck = torch.load(expr_p, map_location="cpu", weights_only=False)
            expr_model = SingingExpressionPredictor(PitchExpressionConfig.from_dict(eck["config"])).to(device).eval()
            expr_model.load_state_dict(eck["state_dict"], strict=True)

    results: dict[str, Any] = {}
    cers: list[float] = []
    octs: list[float] = []

    with torch.inference_mode():
        for b in benchmarks:
            t0 = time.time()
            eff_hum = 0.0 if expression_mode in ("strict", "learned") else float(humanize)
            plan = plan_phrase_frames(
                b["notes"],
                b["lyrics"],
                b["duration_sec"],
                bpm=b["bpm"],
                vibrato_depth_cents=0.0 if expression_mode == "learned" else 18.0,
                humanize=eff_hum,
                seed=int(b["seed"]),
            )
            log2_f0, uv = f0_hz_to_log2_norm(plan.f0_hz)
            ph_ids_t = torch.from_numpy(plan.ph_ids).unsqueeze(0).to(device)
            ph_rel_t = torch.from_numpy(plan.ph_rel_pos).unsqueeze(0).to(device)
            ph_ldur_t = torch.from_numpy(plan.ph_log_dur).unsqueeze(0).to(device)
            log2_f0_t = torch.from_numpy(log2_f0).unsqueeze(0).to(device)
            uv_t = torch.from_numpy(uv).unsqueeze(0).to(device)
            if expr_model is not None:
                log2_f0_t = expr_model.apply_to_log2_f0(
                    ph_ids=ph_ids_t,
                    ph_rel_pos=ph_rel_t,
                    ph_log_dur=ph_ldur_t,
                    note_log2_f0=log2_f0_t,
                    uv_mask=uv_t,
                    strength=1.0,
                )
            ref_m = ref_by_persona.get(b["persona_id"], fallback_ref).unsqueeze(0).to(device)
            with torch.autocast(device_type="cuda", dtype=dtype):
                mel_pred = model.sample_mel(
                    ph_ids=ph_ids_t,
                    ph_rel_pos=ph_rel_t,
                    ph_log_dur=ph_ldur_t,
                    log2_f0_norm=log2_f0_t,
                    uv_mask=uv_t,
                    energy=None,
                    mode_id=torch.tensor([1], device=device, dtype=torch.long),
                    ref_mel=ref_m,
                    steps=steps,
                    guidance_scale=guidance_scale,
                    solver="midpoint",
                    seed=int(b["seed"]),
                )
            wav_44k = voc(mel_pred.transpose(1, 2)).squeeze(0).squeeze(0).float()
            render_sec = round(time.time() - t0, 3)
            wav_np = wav_44k.detach().cpu().numpy().astype(np.float32)
            pk = float(np.max(np.abs(wav_np))) + 1e-9
            if pk > 0.95:
                wav_np = wav_np * (0.92 / pk)
            out_flac = out_dir / f"step_{ckpt_step:06d}_{tag}_{b['key']}.flac"
            sf.write(str(out_flac), wav_np, SVS_SAMPLE_RATE, subtype="PCM_24")

            wav_16k = resamp(wav_44k.unsqueeze(0)).clamp(-1.0, 1.0)
            w_out = whisper(
                {"array": wav_16k.squeeze(0).cpu().numpy().astype(np.float32), "sampling_rate": 16000},
                generate_kwargs={"language": "finnish", "task": "transcribe", "max_new_tokens": 160},
            )
            hyp = str(w_out.get("text", "")).strip()
            cer = min(float(compute_finnish_cer(b["lyrics"], hyp)["cer"]), compute_finnish_cer_nospace(b["lyrics"], hyp))

            n_f0 = max(1, int(round(b["duration_sec"] / 0.010)))
            f0_t = fcpe.infer(
                wav_16k.unsqueeze(-1),
                sr=16000,
                decoder_mode="local_argmax",
                threshold=0.006,
                f0_min=50.0,
                f0_max=1100.0,
                interp_uv=False,
                output_interp_target_length=n_f0,
            )
            pf = measure_fcpe_note_fidelity(b["notes"], f0_t.reshape(-1).detach().cpu().numpy().tolist(), hop_sec=0.010)
            cers.append(cer)
            octs.append(float(pf["fcpe_oct_fold"]))
            results[b["key"]] = {
                "file": out_flac.name,
                "render_sec": render_sec,
                "cer": cer,
                "whisper_fi": hyp,
                "fcpe_oct_fold": float(pf["fcpe_oct_fold"]),
                "fcpe_within_1st": float(pf["fcpe_within_1st"]),
            }

        # Also synthesize 1 held-out GT singing clip (ground-truth MMS_FA timing + FCPE F0) to measure pure model ceiling!
        gt_report: dict[str, Any] = {}
        if gt_val_sing is not None:
            ref_m = ref_by_persona.get(str(gt_val_sing["speaker_id"]), fallback_ref).unsqueeze(0).to(device)
            with torch.autocast(device_type="cuda", dtype=dtype):
                mel_gt = model.sample_mel(
                    ph_ids=gt_val_sing["ph_ids"].long().unsqueeze(0).to(device),
                    ph_rel_pos=gt_val_sing["ph_rel_pos"].float().unsqueeze(0).to(device),
                    ph_log_dur=gt_val_sing["ph_log_dur"].float().unsqueeze(0).to(device),
                    log2_f0_norm=gt_val_sing["log2_f0_norm"].float().unsqueeze(0).to(device),
                    uv_mask=gt_val_sing["uv_mask"].float().unsqueeze(0).to(device),
                    energy=None,
                    mode_id=torch.tensor([1], device=device, dtype=torch.long),
                    ref_mel=ref_m,
                    steps=steps,
                    guidance_scale=guidance_scale,
                    solver="midpoint",
                    seed=9999,
                )
            wav_gt = voc(mel_gt.transpose(1, 2)).squeeze(0).squeeze(0).float()
            wav_np = wav_gt.detach().cpu().numpy().astype(np.float32)
            pk = float(np.max(np.abs(wav_np))) + 1e-9
            if pk > 0.95:
                wav_np = wav_np * (0.92 / pk)
            gt_flac = out_dir / f"step_{ckpt_step:06d}_{tag}_heldout_gt_timing.flac"
            sf.write(str(gt_flac), wav_np, SVS_SAMPLE_RATE, subtype="PCM_24")
            wav_16k = resamp(wav_gt.unsqueeze(0)).clamp(-1.0, 1.0)
            w_out = whisper(
                {"array": wav_16k.squeeze(0).cpu().numpy().astype(np.float32), "sampling_rate": 16000},
                generate_kwargs={"language": "finnish", "task": "transcribe", "max_new_tokens": 160},
            )
            gt_report = {
                "clip_id": gt_val_sing["id"],
                "speaker_id": gt_val_sing["speaker_id"],
                "file": gt_flac.name,
                "whisper_fi": str(w_out.get("text", "")).strip(),
            }

    summary = {
        "ckpt_step": ckpt_step,
        "tag": tag,
        "guidance_scale": guidance_scale,
        "steps": steps,
        "mean_cer": round(sum(cers) / float(max(1, len(cers))), 4),
        "mean_oct_fold": round(sum(octs) / float(max(1, len(octs))), 4),
        "benchmarks": results,
        "heldout_gt_timing": gt_report,
    }
    (out_dir / "eval_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    vol.commit()
    return summary


@app.local_entrypoint()
def main(
    stage: str = "all",
    run_name: str = "finnish_svs_v1",
    cache_name: str = "fi_svs_v1",
    max_steps: int = 40000,
    batch_size: int = 32,
    eval_every: int = 5000,
    ckpt_step: int = 20000,
    guidance_scale: float = 2.0,
    expression_mode: str = "humanize",
    humanize: float = 0.65,
    tag: str = "humanize_20k",
    resume: bool = True,
    smoke: bool = False,
) -> None:
    """Run SVS preprocessing, OT-CFM training, expression predictor training, or checkpoint eval on Modal."""
    if stage == "train_expr":
        res = train_expression.remote(run_name=run_name)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    if stage == "eval":
        res = eval_checkpoint.remote(
            run_name=run_name,
            cache_name=cache_name,
            ckpt_step=ckpt_step,
            guidance_scale=guidance_scale,
            expression_mode=expression_mode,
            humanize=humanize,
            tag=tag,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    if smoke:
        smoke_cache = "fi_svs_smoke"
        smoke_run = "finnish_svs_smoke"
        p_res = preprocess_svs_features.remote(
            cache_name=smoke_cache,
            limit_speech=40,
            limit_sing=40,
            shard_size=100,
            force=True,
        )
        print(json.dumps({"preprocess": p_res}, indent=2))
        t_res = train_svs.remote(
            run_name=smoke_run,
            cache_name=smoke_cache,
            max_steps=200,
            batch_size=16,
            warmup_steps=40,
            eval_every=200,
            log_every=50,
            resume=False,
        )
        print(json.dumps({"train": t_res}, indent=2, ensure_ascii=False))
        return

    if stage in ("preprocess", "all"):
        p_res = preprocess_svs_features.remote(cache_name=cache_name)
        print(json.dumps({"preprocess": p_res}, indent=2))
    if stage in ("train", "all"):
        t_res = train_svs.remote(
            run_name=run_name,
            cache_name=cache_name,
            max_steps=max_steps,
            batch_size=batch_size,
            eval_every=eval_every,
            resume=resume,
        )
        print(json.dumps({"train": t_res}, indent=2, ensure_ascii=False))
