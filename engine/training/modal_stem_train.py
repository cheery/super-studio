#!/usr/bin/env python3
"""Modal.com Pipeline for `WRK-007-light` — ~58.5M Polyphonic MIDI-to-Stem Flow-Matching Synth (Spec 011).

Datasets on `daw-instrument-vol`:
  - `/vol/slakh2100/train` (~300 multi-track songs: Piano, EP, Bass, Strings, Guitar, Brass, Organ, Pad)
  - `/vol/urmp`            (44 real acoustic chamber pieces: Violin, Viola, Cello, Bass, Woodwinds, Brass)

Stages:
  1. `--stage preprocess_stems` (4x L4 parallel, ~10 min, ~$0.55) -> `/vol/stem_cache/stem_v1`
  2. `--stage train_stem`       (1x L40S, 25k steps, ~65 min, ~$2.20) -> `/vol/runs/stem_synth_v1`
  3. `--stage eval_stem`        (1x L4, ~2 min, ~$0.05) -> `/vol/runs/stem_synth_v1/eval_<tag>`
"""
from __future__ import annotations

import copy
import json
import math
import random
import re
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-stem-synth"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
BIGVGAN_ROOT = "/opt/BigVGAN"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Identical layer stack to `modal_svs_train.py` -> instant cached container reuse!
stem_image = (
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
# Stage 1: Sharded 4x L4 Pre-Caching of Slakh2100 + URMP Stems
# ---------------------------------------------------------------------------


@app.function(image=stem_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=24576, timeout=3600)
def preprocess_stem_shard(
    shard_id: int,
    stem_records: list[dict[str, Any]],
    cache_name: str = "stem_v1",
    seg_sec: float = 12.0,
    stride_sec: float = 10.0,
    max_segs_per_stem: int = 12,
) -> dict[str, Any]:
    """Slice active 12s windows from Slakh2100 + URMP stems -> BigVGAN-v2 128-mel + sparse MIDI notes."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio

    from engine.stem_planner import STEM_INST_TO_ID, parse_smf_notes, parse_urmp_notes_txt
    from engine.svs_model import build_slaney_mel_basis, extract_bigvgan_mel
    from engine.svs_planner import SVS_N_FFT, SVS_SAMPLE_RATE, SVS_WIN_SIZE

    t0 = time.time()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device)

    out_root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    out_root.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    class_counts: dict[str, int] = {}
    errors = 0
    mel_sum = 0.0
    mel_sq_sum = 0.0
    mel_count = 0

    for idx, rec in enumerate(stem_records):
        try:
            audio_p = Path(rec["audio_path"])
            note_p = Path(rec["note_path"])
            source = rec["source"]
            inst_class = rec["inst_class"]
            inst_id = STEM_INST_TO_ID[inst_class]
            stem_uid = rec["stem_uid"]
            split = rec["split"]

            if source == "slakh2100":
                notes = parse_smf_notes(note_p.read_bytes(), honor_sustain_pedal=True)
            else:
                notes = parse_urmp_notes_txt(note_p.read_text(encoding="utf-8", errors="ignore"))
            if len(notes) < 3:
                continue

            wav_np, sr = sf.read(str(audio_p), dtype="float32", always_2d=False)
            if wav_np.ndim > 1:
                wav_np = wav_np.mean(axis=1)
            dur_sec = float(len(wav_np)) / float(sr)
            if dur_sec < 2.5:
                continue

            # Stem-level peak normalization preserves natural inter-phrase musical dynamics
            stem_peak = float(np.max(np.abs(wav_np))) if len(wav_np) else 0.0
            if stem_peak < 1e-4:
                continue
            wav_np = wav_np * (0.89 / stem_peak)

            # Resample once per stem to 44.1 kHz
            wav_t = torch.from_numpy(wav_np).unsqueeze(0).to(device)
            if sr != SVS_SAMPLE_RATE:
                wav_44k = torchaudio.functional.resample(wav_t, sr, SVS_SAMPLE_RATE).clamp(-1.0, 1.0)[0]
            else:
                wav_44k = wav_t.clamp(-1.0, 1.0)[0]
            total_samps = int(wav_44k.shape[0])
            total_dur = float(total_samps) / float(SVS_SAMPLE_RATE)

            # Slice active windows (or whole stem if <= seg_sec + 2s)
            win_starts: list[float] = []
            if total_dur <= seg_sec + 2.0:
                win_starts = [0.0]
            else:
                cur = 0.0
                while cur + 4.0 < total_dur:
                    win_starts.append(cur)
                    cur += stride_sec

            # Keep active windows with >= 3 notes and real audio energy
            active_wins: list[tuple[float, float, list[tuple[float, float, int, float]]]] = []
            for w0 in win_starts:
                w1 = min(total_dur, w0 + seg_sec)
                if w1 - w0 < 3.0:
                    continue
                s0_i = int(round(w0 * SVS_SAMPLE_RATE))
                s1_i = min(total_samps, int(round(w1 * SVS_SAMPLE_RATE)))
                seg_w = wav_44k[s0_i:s1_i]
                seg_peak = float(seg_w.abs().max().item())
                seg_rms = float(torch.sqrt(seg_w.pow(2).mean() + 1e-10).item())
                if seg_peak < 0.03 or seg_rms < 0.004:
                    continue
                # Extract notes overlapping [w0, w1], shifted relative to w0
                rel_notes: list[tuple[float, float, int, float]] = []
                for nt in notes:
                    if nt["end_sec"] <= w0 + 0.01 or nt["start_sec"] >= w1 - 0.01:
                        continue
                    rs = max(0.0, float(nt["start_sec"]) - w0)
                    re_ = min(w1 - w0, float(nt["end_sec"]) - w0)
                    if re_ > rs + 0.015:
                        rel_notes.append((round(rs, 4), round(re_, 4), int(round(nt["pitch"])), round(float(nt["velocity"]), 3)))
                if len(rel_notes) < 3:
                    continue
                active_wins.append((w0, w1, rel_notes))

            if not active_wins:
                continue
            # Evenly subsample if a long song has > max_segs_per_stem active windows
            if len(active_wins) > max_segs_per_stem:
                step_f = float(len(active_wins)) / float(max_segs_per_stem)
                active_wins = [active_wins[int(k * step_f)] for k in range(max_segs_per_stem)]

            for w_idx, (w0, w1, rel_notes) in enumerate(active_wins):
                s0_i = int(round(w0 * SVS_SAMPLE_RATE))
                s1_i = min(total_samps, int(round(w1 * SVS_SAMPLE_RATE)))
                seg_w = wav_44k[s0_i:s1_i].unsqueeze(0)
                with torch.inference_mode():
                    mel = extract_bigvgan_mel(
                        seg_w, mel_basis=mel_basis, hann_window=hann_win, n_fft=SVS_N_FFT, win_size=SVS_WIN_SIZE
                    )[0]  # [T, 128]
                T = int(mel.shape[0])
                if T < 120:
                    continue

                mf32 = mel.float()
                mel_sum += float(mf32.sum().item())
                mel_sq_sum += float(mf32.pow(2).sum().item())
                mel_count += T * 128

                items.append(
                    {
                        "id": f"{stem_uid}__w{w_idx:02d}",
                        "stem_uid": stem_uid,
                        "source": source,
                        "inst_class": inst_class,
                        "inst_id": inst_id,
                        "split": split,
                        "duration_sec": round(w1 - w0, 4),
                        "n_frames": T,
                        "mel": mel.detach().cpu().to(torch.float16),
                        "notes": rel_notes,
                    }
                )
                class_counts[inst_class] = class_counts.get(inst_class, 0) + 1

            if (idx + 1) % 100 == 0:
                print(
                    f"[stem shard {shard_id}] {idx + 1}/{len(stem_records)} stems -> {len(items)} segments (err={errors})",
                    flush=True,
                )
        except Exception as exc:
            errors += 1
            if errors <= 5:
                print(f"[stem shard {shard_id}] error on {rec.get('stem_uid')}: {exc}", flush=True)

    shard_name = f"shard_{shard_id:04d}.pt"
    torch.save(items, out_root / shard_name)
    vol.commit()
    return {
        "shard": shard_name,
        "segments": len(items),
        "errors": errors,
        "class_counts": class_counts,
        "mel_sum": mel_sum,
        "mel_sq_sum": mel_sq_sum,
        "mel_count": mel_count,
        "elapsed_sec": round(time.time() - t0, 1),
    }


@app.function(image=stem_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=8192, timeout=1800)
def preprocess_stems(
    cache_name: str = "stem_v1",
    num_shards: int = 4,
    limit_stems: int = 0,
    seed: int = 707,
    force: bool = False,
) -> dict[str, Any]:
    """Scan `/vol/slakh2100/train` + `/vol/urmp`, fan out across 4x L4 workers, and write manifest."""
    import yaml

    from engine.stem_planner import map_gm_program_to_stem_class, map_urmp_code_to_stem_class

    t0 = time.time()
    out_root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    manifest_p = out_root / "cache_manifest.json"
    if manifest_p.is_file() and not force:
        existing = json.loads(manifest_p.read_text(encoding="utf-8"))
        print(f"[preprocess_stems] Cache {cache_name!r} already ready ({existing.get('total_segments')} segs).", flush=True)
        return existing

    records: list[dict[str, Any]] = []
    skipped: dict[str, int] = {}

    # 1. Slakh2100 train tracks
    slakh_root = Path(VOL_MOUNT) / "slakh2100" / "train"
    if slakh_root.is_dir():
        for trk_dir in sorted(slakh_root.iterdir()):
            meta_p = trk_dir / "metadata.yaml"
            if not meta_p.is_file():
                continue
            try:
                meta = yaml.safe_load(meta_p.read_text(encoding="utf-8")) or {}
            except Exception:
                skipped["bad_yaml"] = skipped.get("bad_yaml", 0) + 1
                continue
            stems = meta.get("stems") or {}
            split = "val" if (hash(trk_dir.name) % 20 == 0) else "train"
            for sid, info in stems.items():
                if not info.get("audio_rendered") or not info.get("midi_saved"):
                    continue
                is_drum = bool(info.get("is_drum", False))
                prog = int(info.get("program_num", -1))
                cls = map_gm_program_to_stem_class(prog, is_drum=is_drum)
                if cls is None:
                    skipped["drum_or_excluded"] = skipped.get("drum_or_excluded", 0) + 1
                    continue
                audio_p = trk_dir / "stems" / f"{sid}.flac"
                if not audio_p.is_file():
                    audio_p = trk_dir / "stems" / f"{sid}.wav"
                midi_p = trk_dir / "MIDI" / f"{sid}.mid"
                if not audio_p.is_file() or not midi_p.is_file():
                    continue
                records.append(
                    {
                        "stem_uid": f"slakh_{trk_dir.name}_{sid}",
                        "source": "slakh2100",
                        "inst_class": cls,
                        "audio_path": str(audio_p),
                        "note_path": str(midi_p),
                        "split": split,
                    }
                )

    # 2. URMP real acoustic studio chamber stems
    urmp_root = Path(VOL_MOUNT) / "urmp"
    if urmp_root.is_dir():
        for piece_dir in sorted(urmp_root.iterdir()):
            if not piece_dir.is_dir():
                continue
            split = "val" if (hash(piece_dir.name) % 15 == 0) else "train"
            for wav_p in sorted(piece_dir.glob("AuSep_*.wav")):
                # Filename: AuSep_<idx>_<inst>_<piece>.wav -> Notes_<idx>_<inst>_<piece>.txt
                m = re.match(r"^AuSep_(\d+)_([a-zA-Z]+)_(.+)\.wav$", wav_p.name)
                if not m:
                    continue
                idx_s, code, rest = m.group(1), m.group(2), m.group(3)
                cls = map_urmp_code_to_stem_class(code)
                if cls is None:
                    continue
                note_p = piece_dir / f"Notes_{idx_s}_{code}_{rest}.txt"
                if not note_p.is_file():
                    continue
                records.append(
                    {
                        "stem_uid": f"urmp_{piece_dir.name}_{idx_s}_{code}",
                        "source": "urmp",
                        "inst_class": cls,
                        "audio_path": str(wav_p),
                        "note_path": str(note_p),
                        "split": split,
                    }
                )

    rng = random.Random(seed)
    rng.shuffle(records)
    if limit_stems > 0:
        records = records[:limit_stems]

    print(
        f"[preprocess_stems] Found {len(records)} pitched instrument stems (skipped={skipped}); launching {num_shards} L4 shards...",
        flush=True,
    )
    chunks: list[list[dict[str, Any]]] = [[] for _ in range(num_shards)]
    for i, rec in enumerate(records):
        chunks[i % num_shards].append(rec)

    handles = [preprocess_stem_shard.spawn(sid, chunk, cache_name) for sid, chunk in enumerate(chunks) if chunk]
    results = [h.get() for h in handles]

    total_segs = sum(r["segments"] for r in results)
    total_err = sum(r["errors"] for r in results)
    mel_sum = sum(r["mel_sum"] for r in results)
    mel_sq_sum = sum(r["mel_sq_sum"] for r in results)
    mel_count = max(1, sum(r["mel_count"] for r in results))
    mel_mean = mel_sum / float(mel_count)
    mel_std = math.sqrt(max(1e-6, mel_sq_sum / float(mel_count) - mel_mean * mel_mean))

    class_totals: dict[str, int] = {}
    for r in results:
        for k, v in r["class_counts"].items():
            class_totals[k] = class_totals.get(k, 0) + v

    manifest = {
        "cache_name": cache_name,
        "total_stems_scanned": len(records),
        "total_segments": total_segs,
        "errors": total_err,
        "mel_mean": round(mel_mean, 5),
        "mel_std": round(mel_std, 5),
        "class_counts": dict(sorted(class_totals.items())),
        "shards": [r["shard"] for r in results],
        "elapsed_sec": round(time.time() - t0, 1),
    }
    out_root.mkdir(parents=True, exist_ok=True)
    manifest_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[preprocess_stems] DONE: {json.dumps(manifest)}", flush=True)
    return manifest


# ---------------------------------------------------------------------------
# Stage 2: Train ~58.5M `StemFlowModel` on 1x L40S
# ---------------------------------------------------------------------------


@app.function(image=stem_image, volumes={VOL_MOUNT: vol}, gpu="L40S", cpu=8, memory=49152, timeout=14400)
def train_stem(
    run_name: str = "stem_synth_v1",
    cache_name: str = "stem_v1",
    max_steps: int = 25000,
    batch_size: int = 32,
    lr: float = 3e-4,
    min_lr: float = 2e-5,
    warmup_steps: int = 1000,
    max_crop_frames: int = 448,
    save_every: int = 5000,
    val_every: int = 2500,
    seed: int = 707,
) -> dict[str, Any]:
    """Train ~58.5M polyphonic MIDI-to-Stem `StemFlowModel` with temperature-balanced instrument sampling."""
    import torch

    from engine.stem_model import StemFlowConfig, StemFlowModel
    from engine.stem_planner import STEM_COND_DIM, rasterize_midi_roll
    from engine.svs_planner import SVS_HOP_SEC

    t0 = time.time()
    random.seed(seed)
    torch.manual_seed(seed)
    vol.reload()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    cache_root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    manifest = json.loads((cache_root / "cache_manifest.json").read_text(encoding="utf-8"))

    tr_items: list[dict[str, Any]] = []
    val_items: list[dict[str, Any]] = []
    by_stem: dict[str, list[dict[str, Any]]] = {}
    class_tr_counts: dict[int, int] = {}

    for s_name in manifest["shards"]:
        for it in torch.load(cache_root / s_name, map_location="cpu", weights_only=False):
            if it["split"] == "val":
                val_items.append(it)
            else:
                tr_items.append(it)
                cid = int(it["inst_id"])
                class_tr_counts[cid] = class_tr_counts.get(cid, 0) + 1
                by_stem.setdefault(str(it["stem_uid"]), []).append(it)

    # Temperature-balanced sampling (p ~ count^0.5 -> rare URMP cello/violin/brass get strong representation!)
    tr_weights = [
        (1.0 / math.sqrt(float(max(1, class_tr_counts[int(it["inst_id"])])))) * (1.8 if it["source"] == "urmp" else 1.0)
        for it in tr_items
    ]
    print(
        f"[train_stem] Loaded train={len(tr_items)}, val={len(val_items)}, "
        f"mel_mean={manifest['mel_mean']:.4f}, mel_std={manifest['mel_std']:.4f}",
        flush=True,
    )

    cfg = StemFlowConfig(mel_mean=float(manifest["mel_mean"]), mel_std=float(manifest["mel_std"]))
    model = StemFlowModel(cfg).to(device)
    ema_model = copy.deepcopy(model).eval()
    print(f"[train_stem] StemFlowModel params = {model.count_parameters():,}", flush=True)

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

            # Sample reference timbre mel from another segment of the EXACT SAME stem (zero-shot instrument cloning!)
            stem_pool = by_stem.get(str(it["stem_uid"]), [])
            other = [c for c in stem_pool if c["id"] != it["id"] and int(c["n_frames"]) >= 160]
            if other:
                ref_it = random.choice(other)
                rT = int(ref_it["n_frames"])
                rlen = min(rT, random.randint(172, 300))
                r0 = random.randint(0, rT - rlen)
                ref_m = ref_it["mel"][r0 : r0 + rlen].float()
            else:
                ref_m = torch.zeros((0, 128), dtype=torch.float32)
            refs.append(ref_m)
            max_R = max(max_R, int(ref_m.shape[0]))

        out = {
            "mel": torch.zeros((B, max_T, 128), dtype=torch.float32),
            "roll_cond": torch.zeros((B, max_T, STEM_COND_DIM), dtype=torch.float32),
            "active_mask": torch.zeros((B, max_T), dtype=torch.float32),
            "inst_id": torch.zeros((B,), dtype=torch.long),
            "frame_mask": torch.zeros((B, max_T), dtype=torch.float32),
            "ref_mel": torch.zeros((B, max_R, 128), dtype=torch.float32),
            "ref_mask": torch.zeros((B, max_R), dtype=torch.float32),
        }

        for i, (it, s0, s1) in enumerate(crops):
            L = s1 - s0
            t0_sec = float(s0) * SVS_HOP_SEC
            crop_dur = float(L) * SVS_HOP_SEC
            # Shift sparse notes into crop window [0, crop_dur] and rasterize exact [L, 268] piano-roll!
            crop_notes = []
            for ns, ne, pitch, vel in it["notes"]:
                if ne <= t0_sec + 0.005 or ns >= t0_sec + crop_dur - 0.005:
                    continue
                crop_notes.append(
                    {
                        "start_sec": max(0.0, float(ns) - t0_sec),
                        "end_sec": min(crop_dur, float(ne) - t0_sec),
                        "pitch": int(pitch),
                        "velocity": float(vel),
                    }
                )
            rf = rasterize_midi_roll(crop_notes, crop_dur, target_frames=L, allow_empty=True)
            out["mel"][i, :L] = it["mel"][s0:s1].float()
            out["roll_cond"][i, :L] = torch.from_numpy(rf.roll_cond)
            out["active_mask"][i, :L] = torch.from_numpy(rf.active_mask)
            out["inst_id"][i] = int(it["inst_id"])
            out["frame_mask"][i, :L] = 1.0

            rm = refs[i]
            if rm.shape[0] > 0:
                R = int(rm.shape[0])
                out["ref_mel"][i, :R] = rm
                out["ref_mask"][i, :R] = 1.0

        return {k: v.to(device, non_blocking=True) for k, v in out.items()}

    opt = torch.optim.AdamW(model.parameters(), lr=lr, betas=(0.9, 0.98), weight_decay=0.01)
    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    ckpt_dir = run_dir / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    val_subset = val_items[:256]

    @torch.inference_mode()
    def _eval_val() -> float:
        ema_model.eval()
        tot, nb = 0.0, 0
        for off in range(0, len(val_subset), batch_size):
            b = _collate(val_subset[off : off + batch_size])
            with torch.amp.autocast("cuda", dtype=dtype):
                d = ema_model.compute_cfm_loss(
                    target_mel=b["mel"],
                    roll_cond=b["roll_cond"],
                    active_mask=b["active_mask"],
                    inst_id=b["inst_id"],
                    frame_mask=b["frame_mask"],
                    ref_mel=b["ref_mel"],
                    ref_mask=b["ref_mask"],
                    timbre_drop_prob=0.0,
                    inst_drop_prob=0.0,
                )
            tot += float(d["loss"].item())
            nb += 1
        return tot / float(max(1, nb))

    def _save(path: Path, step_i: int, v_loss: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        torch.save(
            {
                "format": "super-studio-stem-synth-v1",
                "config": cfg.to_dict(),
                "step": step_i,
                "val_loss": round(v_loss, 5),
                "state_dict": {k: v.detach().cpu() for k, v in ema_model.state_dict().items()},
            },
            tmp,
        )
        tmp.replace(path)

    best_val = 999.0
    running_loss = 0.0
    t_log = time.time()
    model.train()

    for step in range(1, max_steps + 1):
        if step <= warmup_steps:
            cur_lr = lr * float(step) / float(max(1, warmup_steps))
        else:
            prog = float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))
            cur_lr = min_lr + 0.5 * (lr - min_lr) * (1.0 + math.cos(math.pi * prog))
        for pg in opt.param_groups:
            pg["lr"] = cur_lr

        b = _collate(random.choices(tr_items, weights=tr_weights, k=batch_size))
        with torch.amp.autocast("cuda", dtype=dtype):
            losses = model.compute_cfm_loss(
                target_mel=b["mel"],
                roll_cond=b["roll_cond"],
                active_mask=b["active_mask"],
                inst_id=b["inst_id"],
                frame_mask=b["frame_mask"],
                ref_mel=b["ref_mel"],
                ref_mask=b["ref_mask"],
                timbre_drop_prob=0.25,
                inst_drop_prob=0.10,
            )

        opt.zero_grad(set_to_none=True)
        losses["loss"].backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()

        decay = min(0.999, (1.0 + step) / (10.0 + step))
        with torch.no_grad():
            for ep, p in zip(ema_model.parameters(), model.parameters()):
                ep.mul_(decay).add_(p.detach(), alpha=1.0 - decay)

        running_loss += float(losses["loss"].item())
        if step % 250 == 0:
            avg_l = running_loss / 250.0
            sps = 250.0 / max(1e-3, time.time() - t_log)
            print(f"[stem step {step:05d}/{max_steps}] loss={avg_l:.4f} lr={cur_lr:.2e} ({sps:.2f} steps/s)", flush=True)
            running_loss = 0.0
            t_log = time.time()

        if step % val_every == 0 or step == max_steps:
            v_loss = _eval_val()
            tag = ""
            if v_loss < best_val:
                best_val = v_loss
                _save(run_dir / "best" / "model.pt", step, v_loss)
                tag = " *NEW BEST*"
            print(f"[stem val {step:05d}] val_loss={v_loss:.4f} (best={best_val:.4f}){tag}", flush=True)
            if step % save_every == 0 or step == max_steps:
                _save(ckpt_dir / f"step_{step:06d}.pt", step, v_loss)
                vol.commit()
            model.train()

    _save(run_dir / "final" / "model.pt", max_steps, best_val)
    vol.commit()
    return {
        "run_name": run_name,
        "max_steps": max_steps,
        "best_val_loss": round(best_val, 5),
        "elapsed_sec": round(time.time() - t0, 1),
    }


# ---------------------------------------------------------------------------
# Stage 3: Evaluate Stem Synth on 5 Core Instruments (`chroma_cosine` + FLACs)
# ---------------------------------------------------------------------------


@app.function(image=stem_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=16384, timeout=900)
def eval_stem(
    run_name: str = "stem_synth_v1",
    ckpt_rel: str = "runs/stem_synth_v1/best/model.pt",
    steps: int = 24,
    guidance_scale: float = 2.0,
    tag: str = "best",
) -> dict[str, Any]:
    """Render 5 dry studio instrument benchmarks + compute chroma fidelity against neutral guide."""
    import numpy as np
    import soundfile as sf
    import torch

    from engine.eval import measure_chroma_fidelity
    from engine.guide_synth import GuideNote, render_notes_to_guide
    from engine.stem_model import StemFlowConfig, StemFlowModel
    from engine.stem_planner import STEM_INST_TO_ID, rasterize_midi_roll
    from engine.svs_planner import SVS_SAMPLE_RATE

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    ck = torch.load(Path(VOL_MOUNT) / ckpt_rel, map_location="cpu", weights_only=False)
    model = StemFlowModel(StemFlowConfig.from_dict(ck["config"])).to(device).eval()
    model.load_state_dict(ck["state_dict"], strict=True)
    vocoder = _load_bigvgan(device)

    # 4-bar D-minor ballad benchmarks (116 BPM -> 8.28s core + 1.5s natural release tail!)
    bpm = 116.0
    spb = 60.0 / bpm
    dm_chords = [
        (0.0, [50, 57, 62, 65]),
        (4.0, [46, 53, 58, 62]),
        (8.0, [48, 53, 57, 60]),
        (12.0, [48, 55, 60, 64]),
    ]
    piano_notes = [
        {"start_sec": (sb + off) * spb, "end_sec": (sb + off + 1.8) * spb, "pitch": p, "velocity": 0.78}
        for sb, ch in dm_chords
        for off, p in ((0.0, ch[0]), (0.5, ch[1]), (1.0, ch[2]), (1.5, ch[3]), (2.0, ch[1]), (2.5, ch[2]), (3.0, ch[3]))
    ]
    bass_notes = [
        {"start_sec": (sb + o) * spb, "end_sec": (sb + o + d) * spb, "pitch": p, "velocity": 0.85}
        for sb, r, f in ((0.0, 38, 45), (4.0, 34, 41), (8.0, 41, 45), (12.0, 36, 40))
        for o, d, p in ((0.0, 1.9, r), (2.0, 1.4, f), (3.5, 0.5, r))
    ]
    strings_notes = [
        {"start_sec": sb * spb, "end_sec": (sb + 3.95) * spb, "pitch": p, "velocity": 0.72}
        for sb, ch in ((0.0, [57, 62, 65]), (4.0, [58, 62, 65]), (8.0, [57, 60, 65]), (12.0, [55, 60, 64]))
        for p in ch
    ]
    cello_notes = [
        {"start_sec": sb * spb, "end_sec": (sb + db) * spb, "pitch": p, "velocity": 0.82}
        for sb, db, p in ((0.0, 2.0, 50), (2.0, 2.0, 53), (4.0, 3.0, 58), (7.0, 1.0, 57), (8.0, 2.0, 53), (10.0, 2.0, 57), (12.0, 4.0, 55))
    ]
    guitar_notes = [
        {"start_sec": (sb + idx * 0.5) * spb, "end_sec": (sb + 3.6) * spb, "pitch": p, "velocity": 0.75}
        for sb, ch in dm_chords
        for idx, p in enumerate(ch + [ch[2], ch[1], ch[3], ch[2]])
    ]

    benchmarks = [
        ("piano_ballad", "piano", piano_notes),
        ("bass_upright", "bass", bass_notes),
        ("strings_pad", "strings", strings_notes),
        ("cello_solo", "cello", cello_notes),
        ("acoustic_guitar", "acoustic_guitar", guitar_notes),
    ]

    core_sec = 16.0 * spb
    total_sec = core_sec + 1.5
    out_dir = Path(VOL_MOUNT) / "runs" / run_name / f"eval_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: list[dict[str, Any]] = []

    for b_idx, (name, inst_cls, notes) in enumerate(benchmarks):
        rf = rasterize_midi_roll(notes, total_sec)
        roll_t = torch.from_numpy(rf.roll_cond).unsqueeze(0).to(device)
        inst_t = torch.tensor([STEM_INST_TO_ID[inst_cls]], dtype=torch.long, device=device)

        t0 = time.time()
        with torch.inference_mode():
            with torch.amp.autocast("cuda", dtype=dtype):
                mel = model.sample_mel(
                    roll_cond=roll_t,
                    inst_id=inst_t,
                    steps=steps,
                    guidance_scale=guidance_scale,
                    seed=500 + b_idx,
                )
            wav = vocoder(mel.float().transpose(1, 2)).squeeze().detach().cpu().numpy().astype(np.float32)
        gen_s = round(time.time() - t0, 2)
        pk = float(np.max(np.abs(wav))) + 1e-9
        if pk > 0.95:
            wav = wav * (0.92 / pk)
        sf.write(str(out_dir / f"{name}.flac"), wav, SVS_SAMPLE_RATE, format="FLAC")

        g_notes = [GuideNote(start_sec=n["start_sec"], end_sec=n["end_sec"], pitch=int(n["pitch"]), velocity=float(n["velocity"])) for n in notes]
        guide = render_notes_to_guide(g_notes, core_sec, sample_rate=SVS_SAMPLE_RATE)
        core_n = min(len(guide), len(wav))
        chroma = measure_chroma_fidelity(guide[:core_n], np.stack([wav[:core_n], wav[:core_n]], axis=-1), sample_rate=SVS_SAMPLE_RATE)
        rec = {
            "name": name,
            "inst_class": inst_cls,
            "chroma_cosine": round(float(chroma["chroma_cosine"]), 4),
            "gen_sec": gen_s,
        }
        report.append(rec)
        print(f"[eval_stem {name}] chroma={rec['chroma_cosine']:.4f} gen={gen_s}s", flush=True)

    mean_chroma = round(float(np.mean([r["chroma_cosine"] for r in report])), 4)
    summary = {"tag": tag, "ckpt_rel": ckpt_rel, "mean_chroma_cosine": mean_chroma, "benchmarks": report}
    (out_dir / "eval_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[eval_stem] SUMMARY ({tag}): mean_chroma_cosine={mean_chroma:.4f}", flush=True)
    return summary


@app.local_entrypoint()
def main(
    stage: str = "preprocess_stems",
    limit_stems: int = 0,
    max_steps: int = 25000,
    ckpt_rel: str = "runs/stem_synth_v1/best/model.pt",
    tag: str = "best",
    force: bool = False,
) -> None:
    if stage == "preprocess_stems":
        res = preprocess_stems.remote(limit_stems=limit_stems, force=force)
    elif stage == "train_stem":
        res = train_stem.remote(max_steps=max_steps)
    elif stage == "eval_stem":
        res = eval_stem.remote(ckpt_rel=ckpt_rel, tag=tag)
    else:
        raise ValueError(f"Unknown stage: {stage!r}")
    print(json.dumps(res, indent=2))
