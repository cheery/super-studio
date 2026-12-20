"""Modal.com training pipeline for `WRK-011` Neural Expressive Gesture Controller (`~6.4M` OT-CFM).

Extracts real 100 Hz 6-channel human performance gestures (`[pitch_dev_cents, amplitude, brightness,
noisiness, onset_impulse, voicing]`) from the dry studio datasets ALREADY on `daw-instrument-vol`:
  1. `/vol/urmp`          — All 44 classical chamber pieces (~140 isolated real solo tracks:
                            violin, viola, cello, double bass, flute, oboe, clarinet, bassoon,
                            sax, trumpet, horn, trombone, tuba) with exact `Notes_*.txt` + `F0s_*.txt`!
  2. `/vol/gtsinger`      — 1,770 real 48 kHz dry studio human singing clips (pop + bel canto, EN/IT/DE/ES)
                            using clean `gtsinger_v2` manifest + exact `.json` note timings + `torchfcpe`!
  3. `/vol/slakh2100/train` — Monophonic/melodic solo stems (solo guitar, solo bass, solo synth lead,
                            solo strings/reeds/brass with mean polyphony <= 1.35) + `torchfcpe`!

Usage:
  modal run engine/training/modal_gesture_train.py --action cache
  modal run engine/training/modal_gesture_train.py --action train --max-steps 20000
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-gesture-v1"
VOLUME_NAME = "daw-instrument-vol"
CACHE_DIR = "/vol/gesture_cache/v1"
RUN_DIR = "/vol/runs/gesture_controller_v1"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "libsndfile1")
    .pip_install(
        "torch==2.4.1",
        "torchaudio==2.4.1",
        "numpy<2.0",
        "scipy",
        "soundfile",
        "pyyaml",
        "torchfcpe",
    )
    .add_local_dir("engine", remote_path="/root/super_studio/engine")
)


def _load_mono_resampled(path: Path, target_sr: int = 44100) -> tuple[Any, int]:
    """Load mono float32 at native sample rate (`extract_physical_gestures` & `_extract_fcpe_100hz` handle 44.1/48k natively)."""
    import numpy as np
    import soundfile as sf

    arr, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    return arr.astype(np.float32, copy=False), int(sr)


def _extract_fcpe_100hz(fcpe_model: Any, wav_44k: Any, sr: int, T_100: int, device: str) -> tuple[Any, Any]:
    """Run `torchfcpe` at 16 kHz (GPU-resampled via torchaudio) -> `(f0_hz[T_100], periodicity[T_100])`."""
    import numpy as np
    import torch
    import torchaudio.functional as TAF

    x_sr = torch.from_numpy(np.asarray(wav_44k, dtype=np.float32)).unsqueeze(0).to(device)
    wav_16k = TAF.resample(x_sr, int(sr), 16000) if int(sr) != 16000 else x_sr
    pk = float(wav_16k.abs().max().item())
    if pk > 1e-4:
        wav_16k = wav_16k * (0.90 / pk)
    x = wav_16k.unsqueeze(-1)  # [1, L, 1]
    with torch.inference_mode():
        f0 = fcpe_model.infer(
            x,
            sr=16000,
            decoder_mode="local_argmax",
            threshold=0.006,
            f0_min=45.0,
            f0_max=1600.0,
            interp_uv=False,
            output_interp_target_length=T_100,
        )
    f0_np = f0.squeeze(0).squeeze(-1).float().cpu().numpy().astype(np.float32)
    per_np = (f0_np > 35.0).astype(np.float32)
    return f0_np, per_np


def _slice_segments(
    wav: Any,
    sr: int,
    notes: list[dict[str, Any]],
    style: str,
    clip_id: str,
    fcpe_model: Any,
    device: str,
    *,
    f0_100_override: Any = None,
    win_sec: float = 8.0,
    hop_sec: float = 6.0,
    max_segs: int | None = None,
) -> list[dict[str, Any]]:
    """Slice a track into active 4-8s expressive performance segments and extract 6-ch 100 Hz targets."""
    import sys

    sys.path.insert(0, "/root/super_studio")
    import numpy as np
    from engine.gesture_schema import (
        GESTURE_RATE_HZ,
        encode_gesture_targets,
        extract_physical_gestures,
        rasterize_score_100hz,
        resolve_gesture_style,
    )

    style_id, style_name = resolve_gesture_style(style)
    total_dur = len(wav) / float(sr)
    if total_dur < 1.5 or not notes:
        return []

    out: list[dict[str, Any]] = []
    starts = [0.0] if total_dur <= win_sec + 1.0 else list(np.arange(0.0, max(0.01, total_dur - 2.5), hop_sec))

    for seg_i, t0 in enumerate(starts):
        if max_segs is not None and len(out) >= max_segs:
            break
        t1 = min(total_dur, t0 + win_sec)
        dur = t1 - t0
        if dur < 2.0:
            continue
        seg_notes = []
        for nt in notes:
            s0, s1 = float(nt["start_sec"]), float(nt["end_sec"])
            if s1 <= t0 + 0.05 or s0 >= t1 - 0.05:
                continue
            seg_notes.append(
                {
                    "start_sec": max(0.0, s0 - t0),
                    "end_sec": min(dur, s1 - t0),
                    "pitch": int(nt["pitch"]),
                    "velocity": float(nt.get("velocity", 0.8)),
                }
            )
        if len(seg_notes) < 2:
            continue

        rs = rasterize_score_100hz(seg_notes, dur, rate_hz=GESTURE_RATE_HZ)
        active_frac = float(np.mean(rs.active_mask))
        if active_frac < 0.25:
            continue

        s0_i = int(round(t0 * sr))
        s1_i = min(len(wav), int(round(t1 * sr)))
        seg_wav = wav[s0_i:s1_i]
        if float(np.max(np.abs(seg_wav))) < 0.01:
            continue

        T = rs.score_cond.shape[0]
        if f0_100_override is not None:
            k0 = int(round(t0 * GESTURE_RATE_HZ))
            k1 = min(len(f0_100_override), k0 + T)
            f0_seg = f0_100_override[k0:k1]
            if len(f0_seg) < T:
                f0_seg = np.pad(f0_seg, (0, T - len(f0_seg)))
            per_seg = (f0_seg > 35.0).astype(np.float32)
        else:
            f0_seg, per_seg = _extract_fcpe_100hz(fcpe_model, seg_wav, sr, T, device)

        curves, pitch_valid, intensity = extract_physical_gestures(
            seg_wav,
            sr,
            rs.nominal_midi,
            rs.active_mask,
            f0_hz=f0_seg,
            periodicity=per_seg,
            rate_hz=GESTURE_RATE_HZ,
        )
        # Require reasonable pitch lock (>= 20% valid active frames) so misaligned tracks don't pollute training
        if float(np.sum(pitch_valid)) / max(1.0, float(np.sum(rs.active_mask))) < 0.20:
            continue

        out.append(
            {
                "id": f"{clip_id}_s{seg_i:03d}",
                "style_id": int(style_id),
                "style": style_name,
                "intensity": float(intensity),
                "score_cond": rs.score_cond.astype(np.float16),
                "target": encode_gesture_targets(curves).astype(np.float16),
                "pitch_valid": pitch_valid.astype(np.float16),
            }
        )
    return out


@app.function(
    gpu="L4",
    image=image,
    volumes={"/vol": vol},
    timeout=3600,
)
def cache_gesture_data(max_slakh_tracks: int = 80, max_gtsinger_clips: int = 1800) -> dict[str, Any]:
    """Extract and shard 100 Hz 6-ch gesture training dataset from URMP + GTSinger + Slakh2100."""
    import sys

    sys.path.insert(0, "/root/super_studio")
    import numpy as np
    import torch
    import torchfcpe
    import yaml

    from engine.gesture_schema import GESTURE_STYLES, URMP_CODE_TO_STYLE
    from engine.stem_planner import parse_smf_notes, parse_urmp_notes_txt

    t_start = time.perf_counter()
    out_dir = Path(CACHE_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    fcpe = torchfcpe.spawn_bundled_infer_model(device=device)

    all_items: list[dict[str, Any]] = []
    counts_by_source: dict[str, int] = {"urmp": 0, "gtsinger": 0, "slakh": 0}
    counts_by_style: dict[str, int] = {s: 0 for s in GESTURE_STYLES}

    # ── 1. URMP (all 44 chamber pieces -> real violin/viola/cello/bass/flute/oboe/cl/bn/sax/tpt/hn/tbn/tba) ──
    urmp_root = Path("/vol/urmp")
    if urmp_root.is_dir():
        for piece_dir in sorted(urmp_root.iterdir()):
            if not piece_dir.is_dir():
                continue
            for wav_p in sorted(piece_dir.glob("AuSep_*.wav")):
                # AuSep_1_vn_01_Jupiter.wav -> Notes_1_vn_01_Jupiter.txt, F0s_1_vn_01_Jupiter.txt
                suffix = wav_p.name[len("AuSep_") : -len(".wav")]
                parts = suffix.split("_")
                code = parts[1].lower() if len(parts) >= 2 else ""
                style = URMP_CODE_TO_STYLE.get(code)
                notes_p = piece_dir / f"Notes_{suffix}.txt"
                f0_p = piece_dir / f"F0s_{suffix}.txt"
                if not style or not notes_p.is_file():
                    continue
                try:
                    notes = parse_urmp_notes_txt(notes_p.read_text(encoding="utf-8", errors="ignore"))
                    wav, sr = _load_mono_resampled(wav_p, 44100)
                    f0_override = None
                    if f0_p.is_file():
                        # URMP F0s_*.txt has `time_sec\tf0_hz` at ~10ms (100 Hz)
                        raw_t, raw_f = [], []
                        for line in f0_p.read_text(encoding="utf-8", errors="ignore").splitlines():
                            cols = line.strip().split()
                            if len(cols) >= 2:
                                raw_t.append(float(cols[0]))
                                raw_f.append(float(cols[1]))
                        if len(raw_t) > 10:
                            dur = len(wav) / float(sr)
                            t_100 = np.arange(int(round(dur * 100.0)), dtype=np.float64) / 100.0
                            f0_override = np.interp(t_100, np.asarray(raw_t), np.asarray(raw_f)).astype(np.float32)
                    segs = _slice_segments(
                        wav, sr, notes, style, f"urmp_{piece_dir.name}_{suffix}", fcpe, device, f0_100_override=f0_override
                    )
                    all_items.extend(segs)
                    counts_by_source["urmp"] += len(segs)
                    counts_by_style[style] += len(segs)
                except Exception as exc:
                    print(f"[urmp skip] {wav_p.name}: {exc}", flush=True)
    print(f"[cache] URMP done: {counts_by_source['urmp']} segs ({time.perf_counter()-t_start:.1f}s)", flush=True)

    # ── 2. GTSinger (real 48 kHz dry studio human singing — pop & bel canto, excluding speech/pharyngeal) ──
    gt_root = Path("/vol/gtsinger")
    gt_seen = 0
    if gt_root.is_dir():
        for json_p in sorted(gt_root.rglob("*.json")):
            if gt_seen >= max_gtsinger_clips:
                break
            p_str = str(json_p)
            if "Paired_Speech_Group" in p_str or "Pharyngeal" in p_str:
                continue
            wav_p = json_p.with_suffix(".wav")
            if not wav_p.is_file():
                continue
            try:
                raw_words = json.loads(json_p.read_text(encoding="utf-8"))
                if not isinstance(raw_words, list):
                    continue
                notes: list[dict[str, Any]] = []
                for w in raw_words:
                    n_starts = w.get("note_start") or []
                    n_ends = w.get("note_end") or []
                    n_pitches = w.get("note") or []
                    for s0, s1, p in zip(n_starts, n_ends, n_pitches):
                        pi = int(round(float(p)))
                        if 36 <= pi <= 96 and float(s1) > float(s0) + 0.03:
                            notes.append({"start_sec": float(s0), "end_sec": float(s1), "pitch": pi, "velocity": 0.85})
                if len(notes) < 2:
                    continue
                wav, sr = _load_mono_resampled(wav_p, 44100)
                segs = _slice_segments(wav, sr, notes, "vocal", f"gt_{gt_seen:05d}", fcpe, device)
                all_items.extend(segs)
                counts_by_source["gtsinger"] += len(segs)
                counts_by_style["vocal"] += len(segs)
                gt_seen += 1
                if gt_seen % 300 == 0:
                    print(f"[cache] GTSinger progress: {gt_seen} clips -> {counts_by_source['gtsinger']} segs ({time.perf_counter()-t_start:.1f}s)", flush=True)
            except Exception as exc:
                if gt_seen < 5:
                    print(f"[gt skip] {json_p.name}: {exc}", flush=True)
    print(f"[cache] GTSinger done: {counts_by_source['gtsinger']} segs ({time.perf_counter()-t_start:.1f}s)", flush=True)

    # ── 3. Slakh2100 monophonic melodic stems (guitar, bass, synth lead, brass, reeds, strings) ──
    slakh_root = Path("/vol/slakh2100/train")
    SLAKH_MAP = {
        "guitar": "plucked_guitar",
        "bass": "plucked_guitar",
        "synth lead": "keyboard_synth",
        "piano": "keyboard_synth",
        "organ": "keyboard_synth",
        "brass": "brass",
        "reed": "woodwind",
        "pipe": "woodwind",
        "strings": "bowed_strings",
    }
    slakh_tracks_done = 0
    if slakh_root.is_dir():
        track_dirs = sorted([d for d in slakh_root.iterdir() if d.is_dir()])
        rng = random.Random(42)
        rng.shuffle(track_dirs)
        for tdir in track_dirs:
            if slakh_tracks_done >= max_slakh_tracks:
                break
            meta_p = tdir / "metadata.yaml"
            if not meta_p.is_file():
                continue
            try:
                meta = yaml.safe_load(meta_p.read_text(encoding="utf-8")) or {}
            except Exception:
                continue
            stems = meta.get("stems") or {}
            picked_any = False
            for sid, info in stems.items():
                if not info.get("audio_rendered") or info.get("is_drum"):
                    continue
                inst_cls = str(info.get("inst_class") or "").strip().lower()
                style = SLAKH_MAP.get(inst_cls)
                if not style:
                    continue
                # Keep classes balanced (cap huge bass/guitar over-dominance)
                if counts_by_style[style] > 2200:
                    continue
                mid_p = tdir / "MIDI" / f"{sid}.mid"
                aud_p = tdir / "stems" / f"{sid}.flac"
                if not aud_p.is_file():
                    aud_p = tdir / "stems" / f"{sid}.wav"
                if not mid_p.is_file() or not aud_p.is_file():
                    continue
                try:
                    notes = parse_smf_notes(mid_p.read_bytes())
                    if len(notes) < 8:
                        continue
                    # Check mean polyphony: keep genuinely melodic/monophonic solo lines (<= 1.35 simultaneous notes)
                    tot_note_dur = sum(max(0.0, float(n["end_sec"]) - float(n["start_sec"])) for n in notes)
                    span_dur = max(1.0, max(float(n["end_sec"]) for n in notes) - min(float(n["start_sec"]) for n in notes))
                    if tot_note_dur / span_dur > 1.35:
                        continue
                    wav, sr = _load_mono_resampled(aud_p, 44100)
                    segs = _slice_segments(
                        wav, sr, notes, style, f"slakh_{tdir.name}_{sid}", fcpe, device,
                        win_sec=8.0, hop_sec=12.0, max_segs=5,
                    )
                    if segs:
                        all_items.extend(segs)
                        counts_by_source["slakh"] += len(segs)
                        counts_by_style[style] += len(segs)
                        picked_any = True
                except Exception:
                    continue
            if picked_any:
                slakh_tracks_done += 1
                if slakh_tracks_done % 10 == 0:
                    print(f"[cache] Slakh progress: {slakh_tracks_done}/{max_slakh_tracks} tracks -> {counts_by_source['slakh']} segs | styles={counts_by_style} ({time.perf_counter()-t_start:.1f}s)", flush=True)
    print(f"[cache] Slakh done: {counts_by_source['slakh']} segs from {slakh_tracks_done} tracks ({time.perf_counter()-t_start:.1f}s)", flush=True)

    # Shuffle & write into ~1000-item shards + manifest
    rng = random.Random(1337)
    rng.shuffle(all_items)
    n_val = max(64, min(400, int(0.05 * len(all_items))))
    val_items = all_items[:n_val]
    train_items = all_items[n_val:]

    torch.save(val_items, out_dir / "val.pt")
    shard_size = 1000
    shard_files = []
    for i in range(0, len(train_items), shard_size):
        sp = out_dir / f"train_shard_{i // shard_size:04d}.pt"
        torch.save(train_items[i : i + shard_size], sp)
        shard_files.append(sp.name)

    manifest = {
        "total_segments": len(all_items),
        "train_segments": len(train_items),
        "val_segments": len(val_items),
        "shards": shard_files,
        "counts_by_source": counts_by_source,
        "counts_by_style": counts_by_style,
        "elapsed_sec": round(time.perf_counter() - t_start, 2),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[cache] COMMITTED: {json.dumps(manifest)}", flush=True)
    return manifest


@app.function(
    gpu="L4",
    image=image,
    volumes={"/vol": vol},
    timeout=3600,
)
def train_gesture_controller(
    max_steps: int = 20000,
    batch_size: int = 64,
    lr: float = 3e-4,
    eval_every: int = 2000,
) -> dict[str, Any]:
    """Train ~6.4M OT-CFM `GestureFlowModel` with style-balanced sampling & EMA."""
    import copy
    import sys

    sys.path.insert(0, "/root/super_studio")
    import numpy as np
    import torch

    from engine.gesture_model import GestureFlowConfig, GestureFlowModel
    from engine.gesture_schema import GESTURE_STYLES, decode_gesture_targets

    t0 = time.perf_counter()
    cache_dir = Path(CACHE_DIR)
    run_dir = Path(RUN_DIR)
    (run_dir / "best").mkdir(parents=True, exist_ok=True)
    manifest = json.loads((cache_dir / "manifest.json").read_text(encoding="utf-8"))
    print(f"[train] Loaded manifest: {manifest}", flush=True)

    train_items: list[dict[str, Any]] = []
    for sf_name in manifest["shards"]:
        train_items.extend(torch.load(cache_dir / sf_name, map_location="cpu", weights_only=False))
    val_items: list[dict[str, Any]] = torch.load(cache_dir / "val.pt", map_location="cpu", weights_only=False)

    # Group train indices by style for balanced sampling across all 6 styles
    by_style: dict[int, list[int]] = {}
    for idx, it in enumerate(train_items):
        by_style.setdefault(int(it["style_id"]), []).append(idx)
    active_styles = sorted(by_style.keys())
    style_buckets = {GESTURE_STYLES[k]: len(v) for k, v in by_style.items()}
    print(f"[train] Train={len(train_items)} Val={len(val_items)} Style buckets={style_buckets}", flush=True)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    cfg = GestureFlowConfig()
    model = GestureFlowModel(cfg).to(device)
    ema = copy.deepcopy(model).eval()
    print(f"[train] GestureFlowModel params={model.count_parameters():,}", flush=True)

    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-2, betas=(0.9, 0.98))
    warmup = min(1000, max(100, max_steps // 15))

    def get_lr(step: int) -> float:
        if step < warmup:
            return lr * (step + 1) / warmup
        prog = (step - warmup) / max(1, max_steps - warmup)
        return lr * (0.05 + 0.95 * 0.5 * (1.0 + math.cos(math.pi * prog)))

    def collate(items: list[dict[str, Any]], max_T: int = 800) -> tuple[torch.Tensor, ...]:
        B = len(items)
        T = min(max_T, max(int(it["target"].shape[0]) for it in items))
        x1 = torch.zeros((B, T, 6), dtype=torch.float32)
        sc = torch.zeros((B, T, 12), dtype=torch.float32)
        pv = torch.zeros((B, T), dtype=torch.float32)
        pm = torch.zeros((B, T), dtype=torch.bool)
        st = torch.zeros((B,), dtype=torch.long)
        inten = torch.zeros((B,), dtype=torch.float32)
        for i, it in enumerate(items):
            L = min(T, int(it["target"].shape[0]))
            x1[i, :L] = torch.from_numpy(np.asarray(it["target"][:L], dtype=np.float32))
            sc[i, :L] = torch.from_numpy(np.asarray(it["score_cond"][:L], dtype=np.float32))
            pv[i, :L] = torch.from_numpy(np.asarray(it["pitch_valid"][:L], dtype=np.float32))
            pm[i, :L] = True
            st[i] = int(it["style_id"])
            inten[i] = float(it["intensity"])
        return x1.to(device), sc.to(device), st.to(device), inten.to(device), pv.to(device), pm.to(device)

    rng = random.Random(42)
    best_val = float("inf")
    ema_decay = 0.995
    log_acc: list[float] = []

    for step in range(1, max_steps + 1):
        cur_lr = get_lr(step)
        for pg in opt.param_groups:
            pg["lr"] = cur_lr

        # Stratified batch sampling across styles
        batch_items = []
        for _ in range(batch_size):
            sid = rng.choice(active_styles)
            batch_items.append(train_items[rng.choice(by_style[sid])])

        x1, sc, st, inten, pv, pm = collate(batch_items)
        model.train()
        opt.zero_grad(set_to_none=True)
        with torch.autocast(device_type=device, dtype=torch.bfloat16, enabled=(device == "cuda")):
            loss, metrics = model.compute_loss(x1, sc, st, inten, pv, pad_mask=pm)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()

        with torch.no_grad():
            for p_ema, p in zip(ema.parameters(), model.parameters()):
                p_ema.lerp_(p, 1.0 - ema_decay)

        log_acc.append(metrics["loss"])
        if step % 250 == 0 or step == 1:
            avg_l = sum(log_acc) / len(log_acc)
            log_acc.clear()
            print(
                f"[step {step:05d}/{max_steps}] lr={cur_lr:.2e} loss={avg_l:.4f} "
                f"pitch_mae={metrics['pitch_mae']:.3f} amp_mae={metrics['amp_mae']:.3f} "
                f"({time.perf_counter()-t0:.1f}s)",
                flush=True,
            )

        if step % eval_every == 0 or step == max_steps:
            ema.eval()
            val_losses = []
            with torch.inference_mode():
                for vi in range(0, len(val_items), batch_size):
                    vb = val_items[vi : vi + batch_size]
                    vx1, vsc, vst, vinten, vpv, vpm = collate(vb)
                    with torch.autocast(device_type=device, dtype=torch.bfloat16, enabled=(device == "cuda")):
                        vl, _ = ema.compute_loss(vx1, vsc, vst, vinten, vpv, pad_mask=vpm)
                    val_losses.append(float(vl.item()))
            mean_val = sum(val_losses) / max(1, len(val_losses))

            # Sample 4 validation clips and check physical realism (vibrato std cents, amp dynamic range)
            sample_batch = val_items[: min(4, len(val_items))]
            vx1, vsc, vst, vinten, vpv, vpm = collate(sample_batch)
            pred_enc = ema.sample_curves(vsc, vst, vinten, steps=12, cfg_scale=1.8, seed=42)
            pred_phys = decode_gesture_targets(pred_enc.float().cpu().numpy())
            gt_phys = decode_gesture_targets(vx1.float().cpu().numpy())
            active_np = vsc[:, :, 0].float().cpu().numpy() > 0.5
            vib_pred = float(np.std(pred_phys[:, :, 0][active_np])) if np.any(active_np) else 0.0
            vib_gt = float(np.std(gt_phys[:, :, 0][active_np])) if np.any(active_np) else 0.0
            amp_pred_rng = float(np.percentile(pred_phys[:, :, 1], 95) - np.percentile(pred_phys[:, :, 1], 5))
            amp_gt_rng = float(np.percentile(gt_phys[:, :, 1], 95) - np.percentile(gt_phys[:, :, 1], 5))

            is_best = mean_val < best_val
            if is_best:
                best_val = mean_val
                ckpt = {
                    "step": step,
                    "val_loss": mean_val,
                    "config": cfg.to_dict(),
                    "styles": list(GESTURE_STYLES),
                    "state_dict": model.state_dict(),
                    "ema_state_dict": ema.state_dict(),
                    "metrics": {
                        "vib_std_cents_pred": round(vib_pred, 2),
                        "vib_std_cents_gt": round(vib_gt, 2),
                        "amp_range_pred": round(amp_pred_rng, 3),
                        "amp_range_gt": round(amp_gt_rng, 3),
                    },
                }
                torch.save(ckpt, run_dir / "best" / "model.pt")
                vol.commit()
            print(
                f"[val {step:05d}] val_loss={mean_val:.4f} (best={best_val:.4f}) "
                f"vib_std={vib_pred:.1f}c (gt {vib_gt:.1f}c) amp_rng={amp_pred_rng:.2f} (gt {amp_gt_rng:.2f})"
                + (" *NEW BEST*" if is_best else ""),
                flush=True,
            )

    summary = {
        "best_val_loss": round(best_val, 5),
        "steps": max_steps,
        "params": model.count_parameters(),
        "elapsed_sec": round(time.perf_counter() - t0, 1),
        "checkpoint": f"{RUN_DIR}/best/model.pt",
    }
    (run_dir / "train_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[train] DONE: {json.dumps(summary)}", flush=True)
    return summary


@app.local_entrypoint()
def main(action: str = "cache", max_steps: int = 20000, batch_size: int = 64) -> None:
    if action == "cache":
        res = cache_gesture_data.remote()
        print("CACHE RESULT:", res)
    elif action == "train":
        res = train_gesture_controller.remote(max_steps=max_steps, batch_size=batch_size)
        print("TRAIN RESULT:", res)
    elif action == "all":
        c = cache_gesture_data.remote()
        print("CACHE RESULT:", c)
        t = train_gesture_controller.remote(max_steps=max_steps, batch_size=batch_size)
        print("TRAIN RESULT:", t)
    else:
        raise SystemExit(f"Unknown action: {action!r} (use cache | train | all)")
