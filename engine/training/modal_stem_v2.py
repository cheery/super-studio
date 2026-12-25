#!/usr/bin/env python3
"""Modal.com Pipeline for `WRK-007-full` — Stem Synth v2: Expressive Neural Drums + Polyphonic MPE + Cross-Element Context (`SPEC-072`).

Warm-starts directly from `/vol/runs/stem_synth_v1/best/model.pt` (`0.00e+00` step-0 identity!) on
existing `daw-instrument-vol` datasets:
  - `/vol/slakh2100/train` (~288 multi-track songs: real studio Drum stems + pitched stems WITH exact
    time-aligned sibling-band `context_mel = mix - target_stem`!)
  - `/vol/urmp`            (44 real acoustic chamber pieces: solo strings/winds/brass WITH exact
    `torchfcpe` continuous `f0_hz` MPE pitch-bend curves + sibling chamber `context_mel`!)

Stages (`~$1.25` total, ~30 min):
  1. `--stage prep`  (4x L4 parallel, ~4 min, ~$0.20)  -> `/vol/stem_cache/stem_v2`
  2. `--stage train` (1x L40S, 14k steps, ~24 min, ~$0.90) -> `/vol/runs/stem_synth_v2`
  3. `--stage eval`  (1x L4, ~1 min, ~$0.02) -> `/vol/runs/stem_synth_v2/eval_v2`

Usage:
  modal run engine/training/modal_stem_v2.py --stage all --max-steps 14000
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import random
import re
import time
from typing import Any

import modal

APP_NAME = "super-studio-stem-synth-v2"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
BIGVGAN_ROOT = "/opt/BigVGAN"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

stem_v2_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg", "libsndfile1")
    .pip_install(
        "torch==2.6.0",
        "torchaudio==2.6.0",
        "numpy>=1.26,<2.3",
        "soundfile",
        "scipy",
        "librosa",
        "pyyaml",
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


# ---------------------------------------------------------------------------
# Stage 1: Sharded 4x L4 Pre-Caching (Drums + Context Mels + URMP MPE F0)
# ---------------------------------------------------------------------------


@app.function(image=stem_v2_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=24576, timeout=3600)
def preprocess_v2_shard(
    shard_id: int,
    song_jobs: list[dict[str, Any]],
    cache_name: str = "stem_v2",
    seg_sec: float = 10.0,
    stride_sec: float = 9.0,
) -> dict[str, Any]:
    """Extract time-aligned `(target_mel, context_mel, notes, optional f0_hz)` windows per song/piece."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio
    from torchfcpe import spawn_bundled_infer_model

    from engine.mixer_dsp import apply_stem_rumble_hpf
    from engine.stem_planner import STEM_INST_TO_ID, parse_smf_notes, parse_urmp_notes_txt
    from engine.svs_model import build_slaney_mel_basis, extract_bigvgan_mel
    from engine.svs_planner import SVS_HOP_LENGTH, SVS_HOP_SEC, SVS_SAMPLE_RATE, SVS_WIN_SIZE

    t0 = time.time()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device)
    fcpe_model = spawn_bundled_infer_model(device=str(device))

    out_root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    out_root.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    class_counts: dict[str, int] = {}
    errors = 0

    def _load_44k_mono(path_s: str) -> np.ndarray | None:
        arr, sr = sf.read(path_s, dtype="float32", always_2d=False)
        mono = arr.mean(axis=1) if arr.ndim > 1 else arr
        if len(mono) < int(2.5 * sr):
            return None
        if sr != SVS_SAMPLE_RATE:
            t_w = torch.from_numpy(mono).unsqueeze(0).to(device)
            mono = torchaudio.functional.resample(t_w, sr, SVS_SAMPLE_RATE).squeeze(0).cpu().numpy()
        return mono.astype(np.float32)

    def _wav_to_mel(wav_1d: np.ndarray) -> torch.Tensor:
        pk = float(np.max(np.abs(wav_1d))) + 1e-9
        norm = (wav_1d * (0.89 / pk)) if pk > 1e-4 else wav_1d
        t_w = torch.from_numpy(norm.astype(np.float32)).unsqueeze(0).to(device)
        with torch.inference_mode():
            return extract_bigvgan_mel(t_w, mel_basis=mel_basis, hann_window=hann_win)[0].cpu()

    for j_idx, job in enumerate(song_jobs):
        try:
            source = str(job["source"])
            split = str(job["split"])
            song_id = str(job["song_id"])
            stems_meta = list(job["stems"])

            # Load all stems of this song once to construct exact time-aligned sibling context mixes!
            loaded: list[tuple[dict[str, Any], np.ndarray]] = []
            max_len = 0
            for sm in stems_meta:
                w = _load_44k_mono(str(sm["audio_path"]))
                if w is None or float(np.max(np.abs(w))) < 1e-4:
                    continue
                loaded.append((sm, w))
                max_len = max(max_len, len(w))
            if not loaded or max_len < int(3.0 * SVS_SAMPLE_RATE):
                continue

            # Build full song mix for O(1) sibling context subtraction (`context = full_mix - target`)
            full_mix = np.zeros((max_len,), dtype=np.float32)
            for _sm, w in loaded:
                full_mix[: len(w)] += w

            # Prioritize drums + up to 4 diverse pitched stems per Slakh song (all stems for URMP!)
            chosen = loaded
            if source == "slakh2100":
                drums_l = [x for x in loaded if x[0]["inst_class"] == "drums"]
                pitched_l = [x for x in loaded if x[0]["inst_class"] != "drums"]
                # Keep at most 1 per class up to 4 pitched stems + all drum stems
                seen_cls: set[str] = set()
                picked_p: list[tuple[dict[str, Any], np.ndarray]] = []
                for x in pitched_l:
                    c = x[0]["inst_class"]
                    if c not in seen_cls:
                        seen_cls.add(c)
                        picked_p.append(x)
                    if len(picked_p) >= 4:
                        break
                chosen = drums_l + picked_p

            for sm, w_target in chosen:
                cls = str(sm["inst_class"])
                inst_id = STEM_INST_TO_ID[cls]
                note_p = Path(str(sm["note_path"]))
                if source == "slakh2100":
                    notes = parse_smf_notes(note_p.read_bytes(), honor_sustain_pedal=(cls != "drums"))
                else:
                    notes = parse_urmp_notes_txt(note_p.read_text(encoding="utf-8", errors="ignore"))
                if len(notes) < 3:
                    continue

                ctx_wav = full_mix[: len(w_target)] - w_target
                has_ctx = float(np.sqrt(np.mean(ctx_wav ** 2))) > 1e-3

                # Strip room/HVAC sub-register rumble from live-mic URMP stems before mel extraction (`BUG-079`)
                if source == "urmp":
                    w_target = apply_stem_rumble_hpf(w_target, SVS_SAMPLE_RATE, cls)

                # Normalize target stem globally to preserve natural internal dynamics
                t_pk = float(np.max(np.abs(w_target))) + 1e-9
                w_norm = (w_target * (0.89 / t_pk)).astype(np.float32)
                c_pk = float(np.max(np.abs(ctx_wav))) + 1e-9
                c_norm = (ctx_wav * (0.89 / c_pk)).astype(np.float32) if has_ctx else np.zeros_like(w_norm)

                dur_sec = float(len(w_norm)) / float(SVS_SAMPLE_RATE)
                max_segs = 10 if cls == "drums" else (12 if source == "urmp" else 6)
                seg_samples = int(round(seg_sec * SVS_SAMPLE_RATE))

                # Extract continuous `torchfcpe` F0 once per URMP solo stem for real MPE pitch-bend!
                full_f0: np.ndarray | None = None
                if source == "urmp":
                    try:
                        t_16 = torchaudio.functional.resample(
                            torch.from_numpy(w_norm).unsqueeze(0).to(device), SVS_SAMPLE_RATE, 16000
                        ).clamp(-1.0, 1.0)
                        n_f0 = max(1, int(round(dur_sec / 0.010)))
                        with torch.inference_mode():
                            f0_t = fcpe_model.infer(
                                t_16.unsqueeze(-1),
                                sr=16000,
                                decoder_mode="local_argmax",
                                threshold=0.006,
                                f0_min=50.0,
                                f0_max=1800.0,
                                interp_uv=False,
                                output_interp_target_length=n_f0,
                            )
                        full_f0 = f0_t.squeeze().detach().cpu().float().numpy().astype(np.float32)
                    except Exception:
                        full_f0 = None

                # Slice active windows
                saved_here = 0
                cur_s = 0.0
                while cur_s + 2.5 < dur_sec and saved_here < max_segs:
                    end_s = min(dur_sec, cur_s + seg_sec)
                    win_notes = [
                        {
                            "start_sec": round(max(0.0, n["start_sec"] - cur_s), 4),
                            "end_sec": round(min(end_s - cur_s, n["end_sec"] - cur_s), 4),
                            "pitch": float(n["pitch"]),
                            "velocity": float(n["velocity"]),
                        }
                        for n in notes
                        if n["end_sec"] > cur_s + 0.02 and n["start_sec"] < end_s - 0.02
                    ]
                    if len(win_notes) >= 3:
                        i0 = int(round(cur_s * SVS_SAMPLE_RATE))
                        i1 = min(len(w_norm), i0 + seg_samples)
                        seg_w = w_norm[i0:i1]
                        if float(np.sqrt(np.mean(seg_w ** 2))) >= 0.008:
                            mel_t = _wav_to_mel(seg_w)
                            n_fr = int(mel_t.shape[0])
                            if has_ctx:
                                seg_c = c_norm[i0:i1]
                                ctx_mel_t = _wav_to_mel(seg_c)[:n_fr]
                                if ctx_mel_t.shape[0] < n_fr:
                                    pad = torch.full((n_fr - ctx_mel_t.shape[0], 128), -11.5)
                                    ctx_mel_t = torch.cat([ctx_mel_t, pad], dim=0)
                            else:
                                ctx_mel_t = None

                            seg_f0_t = None
                            if full_f0 is not None:
                                f_i0 = int(round(cur_s / 0.010))
                                f_i1 = max(f_i0 + 1, int(round(end_s / 0.010)))
                                sub_f0 = full_f0[f_i0:f_i1]
                                if len(sub_f0) >= 4:
                                    sx = np.linspace(0.0, 1.0, len(sub_f0), dtype=np.float64)
                                    dx = np.linspace(0.0, 1.0, n_fr, dtype=np.float64)
                                    seg_f0_t = torch.from_numpy(np.interp(dx, sx, sub_f0).astype(np.float16))

                            items.append(
                                {
                                    "uid": f"{song_id}_{sm['sid']}_s{saved_here:02d}",
                                    "stem_uid": f"{song_id}_{sm['sid']}",
                                    "source": source,
                                    "split": split,
                                    "inst_class": cls,
                                    "inst_id": inst_id,
                                    "n_frames": n_fr,
                                    "dur_sec": round(float(len(seg_w)) / float(SVS_SAMPLE_RATE), 4),
                                    "mel": mel_t.to(torch.float16),
                                    "context_mel": ctx_mel_t.to(torch.float16) if ctx_mel_t is not None else None,
                                    "f0_hz": seg_f0_t,
                                    "notes": win_notes,
                                }
                            )
                            class_counts[cls] = class_counts.get(cls, 0) + 1
                            saved_here += 1
                    cur_s += stride_sec
        except Exception as exc:
            errors += 1
            if errors <= 5:
                print(f"[shard {shard_id}] Error on {job.get('song_id')}: {exc}", flush=True)

        if (j_idx + 1) % 20 == 0:
            print(f"[shard {shard_id}] {j_idx + 1}/{len(song_jobs)} songs -> {len(items)} segments ({(time.time()-t0)/60:.1f}m)", flush=True)

    shard_p = out_root / f"shard_{shard_id:03d}.pt"
    torch.save(items, shard_p)
    vol.commit()
    return {
        "shard": shard_p.name,
        "segments": len(items),
        "class_counts": class_counts,
        "errors": errors,
        "elapsed_min": round((time.time() - t0) / 60.0, 2),
    }


@app.function(image=stem_v2_image, volumes={VOL_MOUNT: vol}, cpu=2, memory=8192, timeout=1800)
def prep_stem_v2_cache(cache_name: str = "stem_v2", num_shards: int = 4, force: bool = False) -> dict[str, Any]:
    import yaml

    from engine.stem_planner import map_gm_program_to_stem_class, map_urmp_code_to_stem_class

    vol.reload()
    out_root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    manifest_p = out_root / "cache_manifest.json"
    if manifest_p.is_file() and not force:
        return json.loads(manifest_p.read_text(encoding="utf-8"))

    song_jobs: list[dict[str, Any]] = []

    # 1. Slakh2100 multi-track songs (ALL drum stems + pitched stems)
    slakh_root = Path(VOL_MOUNT) / "slakh2100" / "train"
    if slakh_root.is_dir():
        for idx, trk_dir in enumerate(sorted(slakh_root.iterdir())):
            meta_p = trk_dir / "metadata.yaml"
            if not meta_p.is_file():
                continue
            try:
                meta = yaml.safe_load(meta_p.read_text(encoding="utf-8")) or {}
            except Exception:
                continue
            stems = meta.get("stems") or {}
            stem_list: list[dict[str, Any]] = []
            for sid, info in stems.items():
                if not info.get("audio_rendered") or not info.get("midi_saved"):
                    continue
                is_drum = bool(info.get("is_drum", False))
                prog = int(info.get("program_num", -1))
                cls = map_gm_program_to_stem_class(prog, is_drum=is_drum, allow_drums=True)
                if cls is None:
                    continue
                audio_p = trk_dir / "stems" / f"{sid}.flac"
                if not audio_p.is_file():
                    audio_p = trk_dir / "stems" / f"{sid}.wav"
                midi_p = trk_dir / "MIDI" / f"{sid}.mid"
                if audio_p.is_file() and midi_p.is_file():
                    stem_list.append(
                        {"sid": sid, "inst_class": cls, "audio_path": str(audio_p), "note_path": str(midi_p)}
                    )
            if stem_list:
                song_jobs.append(
                    {
                        "source": "slakh2100",
                        "song_id": f"slakh_{trk_dir.name}",
                        "split": "val" if (idx % 16 == 0) else "train",
                        "stems": stem_list,
                    }
                )

    # 2. URMP real acoustic chamber pieces (for continuous MPE pitch-bend + chamber context!)
    urmp_root = Path(VOL_MOUNT) / "urmp"
    if urmp_root.is_dir():
        for idx, piece_dir in enumerate(sorted(urmp_root.iterdir())):
            if not piece_dir.is_dir():
                continue
            stem_list = []
            for wav_p in sorted(piece_dir.glob("AuSep_*.wav")):
                m = re.match(r"^AuSep_(\d+)_([a-zA-Z]+)_(.+)\.wav$", wav_p.name)
                if not m:
                    continue
                idx_s, code, rest = m.group(1), m.group(2), m.group(3)
                cls = map_urmp_code_to_stem_class(code)
                note_p = piece_dir / f"Notes_{idx_s}_{code}_{rest}.txt"
                if cls is not None and note_p.is_file():
                    stem_list.append(
                        {"sid": f"{idx_s}_{code}", "inst_class": cls, "audio_path": str(wav_p), "note_path": str(note_p)}
                    )
            if stem_list:
                song_jobs.append(
                    {
                        "source": "urmp",
                        "song_id": f"urmp_{piece_dir.name}",
                        "split": "val" if (idx % 12 == 0) else "train",
                        "stems": stem_list,
                    }
                )

    rng = random.Random(42)
    rng.shuffle(song_jobs)
    print(f"[prep_stem_v2] Launching {num_shards} L4 shards across {len(song_jobs)} songs/pieces...", flush=True)
    chunks: list[list[dict[str, Any]]] = [[] for _ in range(num_shards)]
    for i, j in enumerate(song_jobs):
        chunks[i % num_shards].append(j)
    handles = [preprocess_v2_shard.spawn(sid, ch, cache_name) for sid, ch in enumerate(chunks) if ch]
    results = [h.get() for h in handles]

    tot_cls: dict[str, int] = {}
    for r in results:
        for k, v in r["class_counts"].items():
            tot_cls[k] = tot_cls.get(k, 0) + int(v)
    manifest = {
        "cache_name": cache_name,
        "shards": [r["shard"] for r in results],
        "total_segments": sum(r["segments"] for r in results),
        "total_errors": sum(r["errors"] for r in results),
        "class_counts": tot_cls,
    }
    out_root.mkdir(parents=True, exist_ok=True)
    manifest_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    vol.commit()
    return manifest


# ---------------------------------------------------------------------------
# Stage 2: Warm-Start Train Stem Synth v2 on 1x L40S (Drums + MPE + Context)
# ---------------------------------------------------------------------------
# Stage 1b: Google Magenta Groove MIDI Dataset (1,150 real human acoustic drum
# takes, 44.1 kHz WAV + exact millisecond GM MIDI -> `shard_drums.pt`)
# ---------------------------------------------------------------------------

GROOVE_ZIP_URL = "https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0.zip"

# Normalize Roland TD-11 extended trigger notes onto standard GM Drum keys
_TD11_TO_GM_DRUM: dict[int, int] = {
    22: 42,  # Closed Hi-Hat Edge -> Closed Hi-Hat (42)
    26: 46,  # Open Hi-Hat Edge -> Open Hi-Hat (46)
    35: 36,  # Acoustic Bass Drum -> Bass Drum 1 (36)
    36: 36,  # Kick
    37: 37,  # Side Stick / Rimshot
    38: 38,  # Acoustic Snare
    40: 38,  # Electric/Rim Snare -> Snare (38)
    41: 41,  # Low Floor Tom
    42: 42,  # Closed Hi-Hat
    43: 43,  # High Floor Tom
    44: 44,  # Pedal Hi-Hat
    45: 45,  # Low Tom
    46: 46,  # Open Hi-Hat
    47: 47,  # Low-Mid Tom
    48: 48,  # Hi-Mid Tom
    49: 49,  # Crash Cymbal 1
    50: 50,  # High Tom
    51: 51,  # Ride Cymbal 1
    52: 57,  # Chinese Cymbal -> Crash 2 (57)
    53: 53,  # Ride Bell
    55: 49,  # Splash -> Crash 1 (49)
    57: 57,  # Crash Cymbal 2
    58: 43,  # Floor Tom Rim -> Floor Tom (43)
    59: 59,  # Ride Cymbal 2
}


@app.function(
    image=stem_v2_image,
    volumes={VOL_MOUNT: vol},
    gpu="L4",
    cpu=4,
    memory=16384,
    timeout=3600,
)
def prep_groove_drums_shard(
    cache_name: str = "stem_v2",
    seg_sec: float = 8.0,
    stride_sec: float = 4.0,
    force: bool = False,
) -> dict[str, Any]:
    """Download Google Magenta Groove MIDI Dataset (1.2 GB) and build `shard_drums.pt` for Stem Synth v2."""
    import subprocess
    import zipfile

    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio

    from engine.stem_planner import STEM_INST_TO_ID, parse_smf_notes
    from engine.svs_model import build_slaney_mel_basis, extract_bigvgan_mel
    from engine.svs_planner import SVS_SAMPLE_RATE, SVS_WIN_SIZE

    vol.reload()
    out_root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    out_root.mkdir(parents=True, exist_ok=True)
    shard_p = out_root / "shard_drums.pt"
    manifest_p = out_root / "cache_manifest.json"

    if shard_p.is_file() and not force:
        items_ex = torch.load(shard_p, map_location="cpu", weights_only=False)
        if len(items_ex) >= 500:
            if manifest_p.is_file():
                man = json.loads(manifest_p.read_text(encoding="utf-8"))
                if "shard_drums.pt" not in man.get("shards", []):
                    man["shards"].append("shard_drums.pt")
                    man.setdefault("class_counts", {})["drums"] = len(items_ex)
                    man["total_segments"] = int(man.get("total_segments", 0)) + len(items_ex)
                    manifest_p.write_text(json.dumps(man, indent=2), encoding="utf-8")
                    vol.commit()
            return {"shard": "shard_drums.pt", "segments": len(items_ex), "skipped": True}

    t0 = time.time()
    groove_dir = Path(VOL_MOUNT) / "groove_drums"
    groove_dir.mkdir(parents=True, exist_ok=True)
    zip_p = groove_dir / "groove-v1.0.0.zip"
    extract_dir = groove_dir / "groove"

    if not extract_dir.is_dir() or len(list(groove_dir.rglob("*.wav"))) < 200:
        if not zip_p.is_file() or zip_p.stat().st_size < 500_000_000:
            import urllib.request

            print(f"[groove_drums] Downloading {GROOVE_ZIP_URL} ...", flush=True)
            with urllib.request.urlopen(GROOVE_ZIP_URL, timeout=300) as resp, zip_p.open("wb") as out_f:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out_f.write(chunk)
        print(f"[groove_drums] Extracting {zip_p.name} ({zip_p.stat().st_size / 1e6:.1f} MB) ...", flush=True)
        with zipfile.ZipFile(zip_p, "r") as zf:
            zf.extractall(groove_dir)
        vol.commit()

    wav_files = sorted(groove_dir.rglob("*.wav"))
    print(f"[groove_drums] Found {len(wav_files)} real human drum recordings", flush=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device, dtype=torch.float32)

    items: list[dict[str, Any]] = []
    errors = 0
    drum_id = STEM_INST_TO_ID["drums"]
    seg_samples = int(round(seg_sec * SVS_SAMPLE_RATE))

    for idx, wav_p in enumerate(wav_files):
        mid_p = wav_p.with_suffix(".mid")
        if not mid_p.is_file():
            continue
        try:
            notes_raw = parse_smf_notes(mid_p.read_bytes(), honor_sustain_pedal=False)
            notes = []
            for n in notes_raw:
                gm_p = _TD11_TO_GM_DRUM.get(int(round(n["pitch"])), int(round(n["pitch"])))
                if 21 <= gm_p <= 108:
                    notes.append(
                        {
                            "start_sec": float(n["start_sec"]),
                            "end_sec": float(max(n["end_sec"], n["start_sec"] + 0.05)),
                            "pitch": float(gm_p),
                            "velocity": float(n["velocity"]),
                        }
                    )
            if len(notes) < 4:
                continue

            arr, sr = sf.read(str(wav_p), dtype="float32", always_2d=False)
            mono = arr.mean(axis=1) if arr.ndim > 1 else arr
            if len(mono) < int(2.0 * sr):
                continue
            if sr != SVS_SAMPLE_RATE:
                t_w = torch.from_numpy(mono).unsqueeze(0).to(device)
                mono = torchaudio.functional.resample(t_w, sr, SVS_SAMPLE_RATE).squeeze(0).cpu().numpy()
            pk = float(np.max(np.abs(mono))) + 1e-9
            if pk < 1e-4:
                continue
            w_norm = (mono * (0.89 / pk)).astype(np.float32)
            dur_sec = float(len(w_norm)) / float(SVS_SAMPLE_RATE)
            split = "val" if (idx % 16 == 0) else "train"
            stem_uid = f"groove_{wav_p.stem}"

            saved_here = 0
            cur_s = 0.0
            while cur_s + 2.0 < dur_sec and saved_here < 12:
                end_s = min(dur_sec, cur_s + seg_sec)
                win_notes = [
                    {
                        "start_sec": round(max(0.0, n["start_sec"] - cur_s), 4),
                        "end_sec": round(min(end_s - cur_s, n["end_sec"] - cur_s), 4),
                        "pitch": float(n["pitch"]),
                        "velocity": float(n["velocity"]),
                    }
                    for n in notes
                    if n["end_sec"] > cur_s + 0.01 and n["start_sec"] < end_s - 0.01
                ]
                if len(win_notes) >= 4:
                    i0 = int(round(cur_s * SVS_SAMPLE_RATE))
                    i1 = min(len(w_norm), i0 + seg_samples)
                    seg_w = w_norm[i0:i1]
                    if float(np.sqrt(np.mean(seg_w ** 2))) >= 0.008:
                        s_pk = float(np.max(np.abs(seg_w))) + 1e-9
                        t_seg = torch.from_numpy((seg_w * (0.89 / s_pk)).astype(np.float32)).unsqueeze(0).to(device)
                        with torch.inference_mode():
                            mel_t = extract_bigvgan_mel(t_seg, mel_basis=mel_basis, hann_window=hann_win)[0].cpu()
                        items.append(
                            {
                                "stem_uid": stem_uid,
                                "source": "groove",
                                "split": split,
                                "inst_class": "drums",
                                "inst_id": drum_id,
                                "dur_sec": round(float(len(seg_w)) / float(SVS_SAMPLE_RATE), 4),
                                "mel": mel_t.to(torch.float16),
                                "context_mel": None,
                                "f0_hz": None,
                                "notes": win_notes,
                            }
                        )
                        saved_here += 1
                cur_s += stride_sec
        except Exception as exc:
            errors += 1
            if errors <= 5:
                print(f"[groove_drums] Error on {wav_p.name}: {exc}", flush=True)
        if (idx + 1) % 200 == 0:
            print(f"[groove_drums] {idx + 1}/{len(wav_files)} takes -> {len(items)} segments ({(time.time()-t0)/60:.1f}m)", flush=True)

    torch.save(items, shard_p)
    if manifest_p.is_file():
        man = json.loads(manifest_p.read_text(encoding="utf-8"))
        if "shard_drums.pt" not in man.get("shards", []):
            man["shards"].append("shard_drums.pt")
        man.setdefault("class_counts", {})["drums"] = len(items)
        man["total_segments"] = sum(int(v) for v in man["class_counts"].values())
        manifest_p.write_text(json.dumps(man, indent=2), encoding="utf-8")
    vol.commit()
    return {"shard": "shard_drums.pt", "segments": len(items), "errors": errors, "elapsed_min": round((time.time() - t0) / 60.0, 2)}


# ---------------------------------------------------------------------------
# Stage 2: Warm-Started `L40S` Training (`58.9M` Stem Synth v2)
# ---------------------------------------------------------------------------


@app.function(
    image=stem_v2_image,
    volumes={VOL_MOUNT: vol},
    gpu="L40S",
    cpu=6,
    memory=32768,
    timeout=7200,
)
def train_stem_v2(
    run_name: str = "stem_synth_v2",
    cache_name: str = "stem_v2",
    v1_ckpt_rel: str = "runs/stem_synth_v1/best/model.pt",
    max_steps: int = 14000,
    batch_size: int = 24,
    max_crop_frames: int = 688,  # ~8.0s @ 86.13 Hz
    lr: float = 6e-5,
    min_lr: float = 8e-6,
    warmup_steps: int = 500,
    val_every: int = 2500,
) -> dict[str, Any]:
    import numpy as np
    import torch

    from engine.stem_model import StemFlowConfig, StemFlowModel
    from engine.stem_planner import STEM_COND_DIM, STEM_MPE_DIM, rasterize_midi_roll
    from engine.svs_planner import SVS_HOP_SEC

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device.type == "cuda" else torch.float32
    t0 = time.time()

    # Load v2 cache shards
    root = Path(VOL_MOUNT) / "stem_cache" / cache_name
    man = json.loads((root / "cache_manifest.json").read_text(encoding="utf-8"))
    drum_tr: list[dict[str, Any]] = []
    pitch_tr: list[dict[str, Any]] = []
    urmp_tr: list[dict[str, Any]] = []
    val_pool: list[dict[str, Any]] = []
    by_stem: dict[str, list[dict[str, Any]]] = {}

    for sname in man["shards"]:
        for idx_i, it in enumerate(torch.load(root / sname, map_location="cpu", weights_only=False)):
            it.setdefault("n_frames", int(it["mel"].shape[0]))
            it.setdefault("uid", f"{sname}_{idx_i}")
            if it["split"] == "val":
                val_pool.append(it)
            else:
                if it["inst_class"] == "drums":
                    drum_tr.append(it)
                elif it["source"] == "urmp":
                    urmp_tr.append(it)
                else:
                    pitch_tr.append(it)
                by_stem.setdefault(str(it["stem_uid"]), []).append(it)

    print(
        f"[train_stem_v2] Pools: drums={len(drum_tr)}, pitched_slakh={len(pitch_tr)}, "
        f"urmp_mpe={len(urmp_tr)}, val={len(val_pool)}",
        flush=True,
    )
    if len(drum_tr) == 0:
        raise RuntimeError("No drum segments in cache! Run `prep_groove_drums_shard` before training Stem Synth v2.")

    # Warm-start from `stem_synth_v1` with bit-exact 0.00e+00 step-0 identity!
    v1_ck = torch.load(Path(VOL_MOUNT) / v1_ckpt_rel, map_location="cpu", weights_only=False)
    v1_cfg_d = dict(v1_ck.get("config") or {})
    cfg = StemFlowConfig(
        n_instruments=13,
        d_model=int(v1_cfg_d.get("d_model", 512)),
        n_layers=int(v1_cfg_d.get("n_layers", 10)),
        n_heads=int(v1_cfg_d.get("n_heads", 8)),
        ffn_hidden=int(v1_cfg_d.get("ffn_hidden", 1368)),
        adaln_bottleneck=int(v1_cfg_d.get("adaln_bottleneck", 256)),
        mel_mean=float(v1_cfg_d.get("mel_mean", -6.5)),
        mel_std=float(v1_cfg_d.get("mel_std", 3.2)),
        use_mpe=True,
        use_context=True,
    )
    model = StemFlowModel(cfg).to(device)
    zkeys = model.load_v1_warmstart(v1_ck["state_dict"])
    ema_model = copy.deepcopy(model).eval()
    print(f"[train_stem_v2] Warm-started from {v1_ckpt_rel} (params={model.count_parameters():,}, zero_init={zkeys})", flush=True)

    # 4x LR on new heads + inst_emb so drums, MPE & band context learn rapidly without disturbing v1 timbre!
    fast_params = list(model.inst_emb.parameters())
    if model.mpe_proj is not None:
        fast_params += list(model.mpe_proj.parameters())
    if model.context_proj is not None:
        fast_params += list(model.context_proj.parameters())
    fast_ids = {id(p) for p in fast_params}
    base_params = [p for p in model.parameters() if id(p) not in fast_ids]
    opt = torch.optim.AdamW(
        [
            {"params": base_params, "lr": lr},
            {"params": fast_params, "lr": lr * 4.0},
        ],
        betas=(0.9, 0.98),
        weight_decay=0.01,
    )

    def _build_item_sample(it: dict[str, Any], rng_w: random.Random) -> dict[str, Any]:
        T = int(it["n_frames"])
        if T > max_crop_frames:
            s0 = rng_w.randint(0, T - max_crop_frames)
            s1 = s0 + max_crop_frames
        else:
            s0, s1 = 0, T
        L = s1 - s0
        s0_sec = float(s0) * SVS_HOP_SEC
        s1_sec = float(s1) * SVS_HOP_SEC
        crop_notes = [
            {
                "start_sec": max(0.0, n["start_sec"] - s0_sec),
                "end_sec": min(s1_sec - s0_sec, n["end_sec"] - s0_sec),
                "pitch": n["pitch"],
                "velocity": n["velocity"],
            }
            for n in it["notes"]
            if n["end_sec"] > s0_sec + 0.01 and n["start_sec"] < s1_sec - 0.01
        ]
        f0_sub = None
        if it.get("f0_hz") is not None:
            f0_sub = it["f0_hz"][s0:s1].float().numpy()

        is_drum = it["inst_class"] == "drums"
        rf = rasterize_midi_roll(
            crop_notes,
            float(L) * SVS_HOP_SEC,
            target_frames=L,
            allow_empty=True,
            is_drum=is_drum,
            f0_hz_curve=f0_sub,
        )
        mpe_arr = rf.mpe_cond if rf.mpe_cond is not None else np.zeros((L, STEM_MPE_DIM), dtype=np.float32)

        # Sibling reference timbre clip from same stem
        siblings = by_stem.get(str(it["stem_uid"]), [])
        other = [c for c in siblings if c["uid"] != it["uid"] and int(c["n_frames"]) >= 120]
        if other:
            ref_it = rng_w.choice(other)
            rT = int(ref_it["n_frames"])
            rlen = min(rT, rng_w.randint(172, 344))
            r0 = rng_w.randint(0, rT - rlen)
            ref_m = ref_it["mel"][r0 : r0 + rlen].float()
        else:
            ref_m = torch.zeros((0, 128), dtype=torch.float32)

        ctx_m = it["context_mel"][s0:s1].float() if it.get("context_mel") is not None else None
        return {
            "mel": it["mel"][s0:s1].float(),
            "roll": torch.from_numpy(rf.roll_cond),
            "active": torch.from_numpy(rf.active_mask),
            "mpe": torch.from_numpy(mpe_arr),
            "ctx": ctx_m,
            "has_ctx": 1.0 if ctx_m is not None else 0.0,
            "inst_id": int(it["inst_id"]),
            "ref": ref_m,
        }

    def _collate_cpu(batch: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        B = len(batch)
        max_T = max(int(x["mel"].shape[0]) for x in batch)
        max_R = max(1, max(int(x["ref"].shape[0]) for x in batch))
        mel = torch.zeros((B, max_T, 128), dtype=torch.float32)
        roll = torch.zeros((B, max_T, STEM_COND_DIM), dtype=torch.float32)
        active = torch.zeros((B, max_T), dtype=torch.float32)
        mpe = torch.zeros((B, max_T, STEM_MPE_DIM), dtype=torch.float32)
        ctx = torch.zeros((B, max_T, 128), dtype=torch.float32)
        has_ctx = torch.zeros((B, max_T), dtype=torch.float32)
        fmask = torch.zeros((B, max_T), dtype=torch.float32)
        inst = torch.zeros((B,), dtype=torch.long)
        ref = torch.zeros((B, max_R, 128), dtype=torch.float32)
        rmask = torch.zeros((B, max_R), dtype=torch.float32)

        for i, x in enumerate(batch):
            L = int(x["mel"].shape[0])
            mel[i, :L] = x["mel"]
            roll[i, :L] = x["roll"]
            active[i, :L] = x["active"]
            mpe[i, :L] = x["mpe"]
            if x["ctx"] is not None:
                Lc = min(L, int(x["ctx"].shape[0]))
                ctx[i, :Lc] = x["ctx"][:Lc]
                has_ctx[i, :Lc] = 1.0
            fmask[i, :L] = 1.0
            inst[i] = int(x["inst_id"])
            R = int(x["ref"].shape[0])
            if R > 0:
                ref[i, :R] = x["ref"]
                rmask[i, :R] = 1.0
        return {
            "mel": mel,
            "roll": roll,
            "active": active,
            "mpe": mpe,
            "ctx": ctx,
            "has_ctx": has_ctx,
            "fmask": fmask,
            "inst": inst,
            "ref": ref,
            "rmask": rmask,
        }

    class _StemV2Dataset(torch.utils.data.IterableDataset):
        def __iter__(self):
            wi = torch.utils.data.get_worker_info()
            w_rng = random.Random(100 + (wi.id * 7919 if wi is not None else 0) + int(time.time() * 1000) % 99991)
            while True:
                u = w_rng.random()
                if drum_tr and u < 0.35:
                    it = w_rng.choice(drum_tr)
                elif urmp_tr and u < 0.55:
                    it = w_rng.choice(urmp_tr)
                elif pitch_tr:
                    it = w_rng.choice(pitch_tr)
                else:
                    it = w_rng.choice(drum_tr or urmp_tr)
                yield _build_item_sample(it, w_rng)

    loader = torch.utils.data.DataLoader(
        _StemV2Dataset(),
        batch_size=batch_size,
        num_workers=4,
        prefetch_factor=4,
        pin_memory=(device.type == "cuda"),
        collate_fn=_collate_cpu,
    )
    loader_it = iter(loader)

    val_rng = random.Random(2026)
    val_samples = [_build_item_sample(it, val_rng) for it in val_pool[:192]]

    def _eval_val() -> float:
        ema_model.eval()
        tot = 0.0
        nb = 0
        with torch.inference_mode():
            for off in range(0, len(val_samples), 16):
                b = {k: v.to(device, non_blocking=True) for k, v in _collate_cpu(val_samples[off : off + 16]).items()}
                with torch.amp.autocast("cuda", dtype=dtype):
                    res = ema_model.compute_cfm_loss(
                        target_mel=b["mel"],
                        roll_cond=b["roll"],
                        active_mask=b["active"],
                        inst_id=b["inst"],
                        frame_mask=b["fmask"],
                        ref_mel=b["ref"],
                        ref_mask=b["rmask"],
                        mpe_cond=b["mpe"],
                        context_mel=b["ctx"],
                        has_context=b["has_ctx"],
                        timbre_drop_prob=0.0,
                        inst_drop_prob=0.0,
                        mpe_drop_prob=0.0,
                        context_drop_prob=0.0,
                    )
                tot += float(res["loss"].detach())
                nb += 1
        return tot / max(1, nb)

    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    (run_dir / "best").mkdir(parents=True, exist_ok=True)
    (run_dir / "final").mkdir(parents=True, exist_ok=True)

    def _save_ckpt(path: Path, step: int, vl: float) -> None:
        torch.save(
            {
                "format": "super-studio-stem-synth-v2",
                "step": int(step),
                "val_loss": round(float(vl), 5),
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
            cur_lr = lr * float(step) / float(max(1, warmup_steps))
        else:
            prog = float(step - warmup_steps) / float(max(1, max_steps - warmup_steps))
            cur_lr = min_lr + 0.5 * (lr - min_lr) * (1.0 + math.cos(math.pi * prog))
        opt.param_groups[0]["lr"] = cur_lr
        opt.param_groups[1]["lr"] = cur_lr * 4.0

        b = {k: v.to(device, non_blocking=True) for k, v in next(loader_it).items()}
        with torch.amp.autocast("cuda", dtype=dtype):
            losses = model.compute_cfm_loss(
                target_mel=b["mel"],
                roll_cond=b["roll"],
                active_mask=b["active"],
                inst_id=b["inst"],
                frame_mask=b["fmask"],
                ref_mel=b["ref"],
                ref_mask=b["rmask"],
                mpe_cond=b["mpe"],
                context_mel=b["ctx"],
                has_context=b["has_ctx"],
                timbre_drop_prob=0.25,
                inst_drop_prob=0.10,
                mpe_drop_prob=0.25,
                context_drop_prob=0.35,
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
            el = (time.time() - t0) / 60.0
            print(
                f"[stem_v2 {step:05d}/{max_steps}] loss={float(losses['loss'].detach()):.4f} "
                f"(l1={float(losses['l1_loss']):.4f} mse={float(losses['mse_loss']):.4f}) "
                f"lr={cur_lr:.2e} t={el:.1f}m",
                flush=True,
            )

        if step % val_every == 0 or step == max_steps:
            vl = _eval_val()
            model.train()
            print(f"[stem_v2 val @ {step:05d}] val_loss={vl:.4f} (best={best_val:.4f})", flush=True)
            if vl < best_val:
                best_val = vl
                _save_ckpt(run_dir / "best" / "model.pt", step, vl)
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
# Stage 3: Expressive Drums + MPE Violin + Context-Locked Band Showcase Eval
# ---------------------------------------------------------------------------


@app.function(image=stem_v2_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=16384, timeout=900)
def eval_stem_v2(
    ckpt_rel: str = "runs/stem_synth_v2/best/model.pt",
    out_rel: str = "runs/stem_synth_v2/eval_v2",
) -> dict[str, Any]:
    import numpy as np
    import soundfile as sf
    import torch

    from engine.stem_model import StemFlowConfig, StemFlowModel
    from engine.stem_planner import STEM_INST_TO_ID, rasterize_midi_roll
    from engine.svs_model import build_slaney_mel_basis, extract_bigvgan_mel
    from engine.svs_planner import SVS_SAMPLE_RATE, SVS_WIN_SIZE

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    ck = torch.load(Path(VOL_MOUNT) / ckpt_rel, map_location="cpu", weights_only=False)
    model = StemFlowModel(StemFlowConfig.from_dict(ck["config"])).to(device).eval()
    model.load_state_dict(ck["state_dict"], strict=True)
    voc = _load_bigvgan(device)
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device)

    out_dir = Path(VOL_MOUNT) / out_rel
    out_dir.mkdir(parents=True, exist_ok=True)
    dur_sec = 8.4  # 4 bars @ 120 BPM + tail

    # 1. Expressive Neural Drum Groove (kick, ghost snares, rimshots, closed/open hats, tom fill, crash, triangle!)
    drum_notes: list[dict[str, Any]] = [{"start_beat": 0.0, "dur_beats": 0.5, "pitch": 49, "velocity": 118}]
    for bar in range(4):
        b = bar * 4.0
        for sb, p, v in [
            (0.0, 36, 120), (0.5, 42, 74), (0.75, 38, 34), (1.0, 38, 114), (1.5, 46, 92),
            (2.0, 36, 112), (2.25, 38, 30), (2.5, 36, 102), (2.75, 42, 70), (3.0, 38, 118),
            (3.5, 42, 80), (3.75, 37, 88),
        ]:
            drum_notes.append({"start_beat": b + sb, "dur_beats": 0.25, "pitch": p, "velocity": v})
        if bar == 1:
            drum_notes.append({"start_beat": b + 2.5, "dur_beats": 0.5, "pitch": 81, "velocity": 96})  # Triangle!
        if bar == 3:
            for ti, tp in enumerate((48, 47, 45, 43)):
                drum_notes.append({"start_beat": b + 3.0 + ti * 0.25, "dur_beats": 0.25, "pitch": tp, "velocity": 100 + ti * 6})

    rf_drm = rasterize_midi_roll(drum_notes, dur_sec, bpm=120.0, is_drum=True)
    with torch.inference_mode():
        with torch.amp.autocast("cuda", dtype=torch.bfloat16):
            mel_drm = model.sample_mel(
                roll_cond=torch.from_numpy(rf_drm.roll_cond).unsqueeze(0).to(device),
                inst_id=torch.tensor([STEM_INST_TO_ID["drums"]], device=device, dtype=torch.long),
                steps=24, guidance_scale=1.8, seed=42,
            )
        wav_drm = voc(mel_drm.transpose(1, 2).float()).squeeze().cpu().numpy().astype(np.float32)
    wav_drm = wav_drm * (0.90 / (float(np.max(np.abs(wav_drm))) + 1e-9))
    sf.write(out_dir / "01_neural_drums_groove.wav", wav_drm, SVS_SAMPLE_RATE)

    # 2. Native MPE Violin with SPEC-026 Slide (+2 st) & Lush Vibrato (±40c)
    vln_notes = [
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 69, "velocity": 96, "shells": [{"type": "vibrato", "depth_cents": 40, "rate_hz": 5.6}]},
        {"start_beat": 2.0, "dur_beats": 2.0, "pitch": 72, "velocity": 104, "shells": [{"type": "slide", "from_semitones": -2.0, "dur_beats": 0.6}, {"type": "vibrato", "depth_cents": 42, "rate_hz": 5.8}]},
        {"start_beat": 4.0, "dur_beats": 2.0, "pitch": 76, "velocity": 110, "shells": [{"type": "slide", "from_semitones": -2.0, "dur_beats": 0.5}, {"type": "vibrato", "depth_cents": 45, "rate_hz": 6.0}]},
        {"start_beat": 6.0, "dur_beats": 2.0, "pitch": 74, "velocity": 98, "shells": [{"type": "fall", "semitones": -2.0, "dur_beats": 0.6}]},
        {"start_beat": 8.0, "dur_beats": 4.0, "pitch": 69, "velocity": 100, "shells": [{"type": "vibrato", "depth_cents": 38, "rate_hz": 5.4}]},
    ]
    rf_vln = rasterize_midi_roll(vln_notes, dur_sec, bpm=120.0)
    with torch.inference_mode():
        with torch.amp.autocast("cuda", dtype=torch.bfloat16):
            mel_vln = model.sample_mel(
                roll_cond=torch.from_numpy(rf_vln.roll_cond).unsqueeze(0).to(device),
                inst_id=torch.tensor([STEM_INST_TO_ID["violin"]], device=device, dtype=torch.long),
                mpe_cond=torch.from_numpy(rf_vln.mpe_cond).unsqueeze(0).to(device) if rf_vln.mpe_cond is not None else None,
                steps=24, guidance_scale=1.8, seed=42,
            )
        wav_vln = voc(mel_vln.transpose(1, 2).float()).squeeze().cpu().numpy().astype(np.float32)
    wav_vln = wav_vln * (0.88 / (float(np.max(np.abs(wav_vln))) + 1e-9))
    sf.write(out_dir / "02_mpe_violin_slide_vibrato.wav", wav_vln, SVS_SAMPLE_RATE)

    # 3. Context-Locked Bass listening to `01_neural_drums_groove` (`context_mel`)!
    ctx_drm_mel = extract_bigvgan_mel(torch.from_numpy(wav_drm).unsqueeze(0).to(device), mel_basis=mel_basis, hann_window=hann_win)
    bass_notes = []
    for bar, r in enumerate((45, 41, 48, 43)):  # Am | F | C | G
        b = bar * 4.0
        for sb, dp in ((0.0, 0), (1.5, 0), (2.0, 7), (2.5, 0), (3.5, 5)):
            bass_notes.append({"start_beat": b + sb, "dur_beats": 0.45, "pitch": r + dp, "velocity": 102})
    rf_bas = rasterize_midi_roll(bass_notes, dur_sec, bpm=120.0, target_frames=int(ctx_drm_mel.shape[1]))
    with torch.inference_mode():
        with torch.amp.autocast("cuda", dtype=torch.bfloat16):
            mel_bas = model.sample_mel(
                roll_cond=torch.from_numpy(rf_bas.roll_cond).unsqueeze(0).to(device),
                inst_id=torch.tensor([STEM_INST_TO_ID["bass"]], device=device, dtype=torch.long),
                context_mel=ctx_drm_mel,
                steps=24, guidance_scale=1.8, seed=42,
            )
        wav_bas = voc(mel_bas.transpose(1, 2).float()).squeeze().cpu().numpy().astype(np.float32)
    wav_bas = wav_bas * (0.88 / (float(np.max(np.abs(wav_bas))) + 1e-9))
    sf.write(out_dir / "03_bass_context_locked.wav", wav_bas, SVS_SAMPLE_RATE)

    # 4. Context-Locked Piano listening to `Drums + Bass` -> Cohesive Full Band Mix!
    L_mix = min(len(wav_drm), len(wav_bas))
    db_mix = (0.55 * wav_drm[:L_mix] + 0.45 * wav_bas[:L_mix]).astype(np.float32)
    ctx_db_mel = extract_bigvgan_mel(torch.from_numpy(db_mix).unsqueeze(0).to(device), mel_basis=mel_basis, hann_window=hann_win)
    pno_notes = []
    for bar, ch in enumerate(([57, 60, 64, 69], [53, 57, 60, 65], [60, 64, 67, 72], [55, 59, 62, 67])):
        b = bar * 4.0
        for sb in (0.0, 1.5, 2.5):
            for p in ch:
                pno_notes.append({"start_beat": b + sb, "dur_beats": 0.9, "pitch": p, "velocity": 90})
    rf_pno = rasterize_midi_roll(pno_notes, dur_sec, bpm=120.0, target_frames=int(ctx_db_mel.shape[1]))
    with torch.inference_mode():
        with torch.amp.autocast("cuda", dtype=torch.bfloat16):
            mel_pno = model.sample_mel(
                roll_cond=torch.from_numpy(rf_pno.roll_cond).unsqueeze(0).to(device),
                inst_id=torch.tensor([STEM_INST_TO_ID["piano"]], device=device, dtype=torch.long),
                context_mel=ctx_db_mel,
                steps=24, guidance_scale=1.8, seed=42,
            )
        wav_pno = voc(mel_pno.transpose(1, 2).float()).squeeze().cpu().numpy().astype(np.float32)
    wav_pno = wav_pno * (0.85 / (float(np.max(np.abs(wav_pno))) + 1e-9))
    L_all = min(L_mix, len(wav_pno))
    band = (0.42 * wav_drm[:L_all] + 0.32 * wav_bas[:L_all] + 0.34 * wav_pno[:L_all]).astype(np.float32)
    band = band * (0.92 / (float(np.max(np.abs(band))) + 1e-9))
    sf.write(out_dir / "04_full_band_cohesive_mix.wav", band, SVS_SAMPLE_RATE)

    report = {
        "ckpt": ckpt_rel,
        "samples": {
            "01_neural_drums_groove": {"rms_db": round(20.0 * math.log10(float(np.sqrt(np.mean(wav_drm ** 2))) + 1e-9), 2)},
            "02_mpe_violin_slide_vibrato": {"rms_db": round(20.0 * math.log10(float(np.sqrt(np.mean(wav_vln ** 2))) + 1e-9), 2)},
            "03_bass_context_locked": {"rms_db": round(20.0 * math.log10(float(np.sqrt(np.mean(wav_bas ** 2))) + 1e-9), 2)},
            "04_full_band_cohesive_mix": {"rms_db": round(20.0 * math.log10(float(np.sqrt(np.mean(band ** 2))) + 1e-9), 2)},
        },
    }
    (out_dir / "eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    vol.commit()
    return report


@app.local_entrypoint()
def main(stage: str = "all", max_steps: int = 14000, force_prep: bool = False) -> None:
    if stage in ("prep", "all"):
        prep = prep_stem_v2_cache.remote(force=force_prep)
        print("PREP RESULT:", json.dumps(prep, indent=2), flush=True)
    if stage in ("prep", "drums", "drums_train_eval", "all"):
        drm = prep_groove_drums_shard.remote(force=force_prep)
        print("DRUMS PREP RESULT:", json.dumps(drm, indent=2), flush=True)
    if stage in ("train", "train_eval", "drums_train_eval", "all"):
        tr = train_stem_v2.remote(max_steps=max_steps)
        print("TRAIN RESULT:", json.dumps(tr, indent=2), flush=True)
    if stage in ("eval", "train_eval", "drums_train_eval", "all"):
        ev = eval_stem_v2.remote()
        print("EVAL RESULT:", json.dumps(ev, indent=2), flush=True)
