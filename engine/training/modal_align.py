#!/usr/bin/env python3
"""Standalone Modal.com Finnish Forced Alignment (`MMS_FA`) + F0 (`torchfcpe`) pipeline (`WRK-005a`).

Aligns `/vol/finnish_vocal_hq` (6,920 high-bandwidth Finnish clips on `daw-instrument-vol`) to:
  1. Contiguous, gap-free Finnish IPA phoneme & word timestamps (`engine/training/alignment.py`)
  2. 100 Hz (`hop_sec = 0.010`) F0 (Hz, `0.0` = unvoiced) + RMS energy in sharded `.npz` bundles
  3. Non-destructive per-clip QC (`mean_score`, `voiced_ratio`, `speech_coverage`, `ok`, `reject_reasons`)

Usage:
  1. Tiny 10-clip smoke test (~15s on L4, < $0.05; writes to `/vol/aligned/finnish_vocal_hq_smoke_10`):
       modal run engine/training/modal_align.py --limit 10
  2. Full 6,920-clip alignment (~15-25 GPU-min on L4, ~5-8 min wall-clock sharded, ~$0.35-$0.50):
       modal run engine/training/modal_align.py
  3. Inspect summary locally:
       modal volume get daw-instrument-vol aligned/finnish_vocal_hq/summary.json ./align_summary.json
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-finnish-align"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
F0_HOP_SEC = 0.010  # 100 Hz

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

align_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "libsndfile1")
    .pip_install(
        "torch==2.6.0",
        "torchaudio==2.6.0",
        "numpy>=1.26,<2.3",
        "soundfile",
        "scipy",
        "torchfcpe",
        "tqdm",
    )
    .env(
        {
            "PYTHONPATH": "/app",
            "TORCH_HOME": f"{VOL_MOUNT}/torch_cache",
            "HF_HOME": f"{VOL_MOUNT}/hf_cache",
        }
    )
    .add_local_dir("engine", remote_path="/app/engine")
)

cpu_image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("numpy>=1.26,<2.3")
    .env({"PYTHONPATH": "/app"})
    .add_local_dir("engine", remote_path="/app/engine")
)


def _compute_frame_rms(mono_f32: Any, sr: int, n_frames: int, hop_sec: float = F0_HOP_SEC) -> Any:
    """Compute frame-aligned RMS energy (`[0, 1]`, float32) matching `n_frames` at `hop_sec`."""
    import numpy as np

    hop = max(1, int(round(hop_sec * sr)))
    win = max(hop * 2, int(round(0.025 * sr)))
    half = win // 2
    padded = np.pad(mono_f32.astype(np.float32), (half, half), mode="reflect")
    rms = np.zeros(n_frames, dtype=np.float32)
    n_pad = len(padded)
    for i in range(n_frames):
        c = min(n_pad - win, i * hop)
        if c < 0:
            c = 0
        seg = padded[c : c + win]
        rms[i] = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2))) if len(seg) > 0 else 0.0
    return rms


@app.function(image=cpu_image, volumes={VOL_MOUNT: vol}, cpu=2, memory=4096, timeout=600)
def load_finnish_manifest(limit: int = 0) -> list[dict[str, Any]]:
    """Read `/vol/finnish_vocal_hq/manifest.jsonl` on the volume (optionally capped to `limit` clips)."""
    manifest_p = Path(VOL_MOUNT) / "finnish_vocal_hq" / "manifest.jsonl"
    if not manifest_p.is_file():
        raise RuntimeError(
            f"Missing {manifest_p}. Run `modal run engine/training/modal_collectors.py --dataset finnish_hq` first."
        )
    records: list[dict[str, Any]] = []
    for raw_line in manifest_p.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        records.append(json.loads(raw_line))
        if limit > 0 and len(records) >= limit:
            break
    return records


@app.cls(
    image=align_image,
    volumes={VOL_MOUNT: vol},
    gpu="L4",
    cpu=4,
    memory=16384,
    timeout=3600,
    max_containers=4,
)
class FinnishAligner:
    """GPU container holding warm `MMS_FA` forced aligner + `torchfcpe` pitch tracker."""

    @modal.enter()
    def setup(self) -> None:
        import torch
        from torchaudio.pipelines import MMS_FA as mms_bundle
        from torchfcpe import spawn_bundled_infer_model

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.mms_sr = int(mms_bundle.sample_rate)  # 16000
        self.mms_model = mms_bundle.get_model(with_star=False).to(self.device).eval()
        self.mms_tokenizer = mms_bundle.get_tokenizer()
        self.mms_aligner = mms_bundle.get_aligner()
        self.mms_labels = mms_bundle.get_labels(star=None)
        self.fcpe_model = spawn_bundled_infer_model(device=str(self.device))
        print(f"[FinnishAligner] Loaded MMS_FA + torchfcpe on {self.device}", flush=True)

    @modal.method()
    def align_shard(
        self,
        shard_idx: int,
        records: list[dict[str, Any]],
        out_dir_str: str,
        force: bool = False,
    ) -> dict[str, Any]:
        import numpy as np
        import soundfile as sf
        import torch
        import torchaudio

        from engine.training.alignment import (
            CharSpan,
            build_mms_subword_transcript,
            evaluate_alignment_quality,
            prepare_alignment_words,
            project_char_spans_to_ipa,
        )

        t0 = time.time()
        out_root = Path(out_dir_str)
        shard_jsonl = out_root / "shards" / f"shard_{shard_idx:03d}.jsonl"
        f0_npz = out_root / "f0_shards" / f"f0_shard_{shard_idx:03d}.npz"
        shard_jsonl.parent.mkdir(parents=True, exist_ok=True)
        f0_npz.parent.mkdir(parents=True, exist_ok=True)

        if shard_jsonl.is_file() and f0_npz.is_file() and not force:
            n_existing = sum(1 for ln in shard_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip())
            if n_existing == len(records):
                print(f"[shard {shard_idx:03d}] Already complete ({n_existing} clips), skipping.", flush=True)
                return {"shard_idx": shard_idx, "count": n_existing, "skipped": True}

        out_records: list[dict[str, Any]] = []
        npz_arrays: dict[str, Any] = {}
        n_ok = 0
        n_err = 0

        for idx_in_shard, rec in enumerate(records):
            clip_id = str(rec.get("id") or f"clip_{shard_idx:03d}_{idx_in_shard:05d}")
            wav_path = Path(str(rec.get("wav_path", "")))
            text = str(rec.get("text", "")).strip()

            base_entry: dict[str, Any] = {
                "id": clip_id,
                "wav_path": str(wav_path),
                "text": text,
                "source": str(rec.get("source", "unknown")),
                "speaker_id": str(rec.get("speaker_id", "unknown")),
                "gender": str(rec.get("gender", "unknown")),
                "sample_rate": int(rec.get("sample_rate", 0)),
                "duration_sec": float(rec.get("duration_sec", 0.0)),
                "aligner": "mms_fa",
                "f0_extractor": "torchfcpe",
                "f0_hop_sec": F0_HOP_SEC,
                "f0_shard": f"f0_shards/f0_shard_{shard_idx:03d}.npz",
            }

            try:
                if not wav_path.is_file():
                    raise FileNotFoundError(f"Missing wav: {wav_path}")

                words = prepare_alignment_words(text)
                if not words:
                    raise ValueError("Transcript produced zero alignable Finnish words")
                mms_subwords = build_mms_subword_transcript(words)

                arr, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
                mono = (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32)
                duration_sec = float(len(mono)) / float(max(1, sr))
                if duration_sec < 0.25:
                    raise ValueError(f"Audio too short: {duration_sec:.3f}s")
                base_entry["sample_rate"] = int(sr)
                base_entry["duration_sec"] = round(duration_sec, 4)

                wav_t = torch.from_numpy(mono).unsqueeze(0)  # [1, N]
                if sr != self.mms_sr:
                    wav_16k = torchaudio.functional.resample(wav_t, orig_freq=sr, new_freq=self.mms_sr).clamp(-1.0, 1.0)
                else:
                    wav_16k = wav_t.clamp(-1.0, 1.0)
                wav_16k_dev = wav_16k.to(self.device)

                # 1. Forced alignment via MMS_FA
                tokens = self.mms_tokenizer(mms_subwords)
                with torch.inference_mode():
                    emissions, _ = self.mms_model(wav_16k_dev)
                    emissions = torch.log_softmax(emissions, dim=-1)
                emission_0 = emissions[0].detach().cpu()
                token_spans_by_sw = self.mms_aligner(emission_0, tokens)

                n_em_frames = int(emission_0.shape[0])
                sec_per_frame = duration_sec / float(max(1, n_em_frames))

                char_spans: list[CharSpan] = []
                for sw_str, sw_spans in zip(mms_subwords, token_spans_by_sw):
                    if len(sw_spans) != len(sw_str):
                        raise ValueError(f"MMS_FA span length mismatch for {sw_str!r}: {len(sw_spans)} != {len(sw_str)}")
                    for sp in sw_spans:
                        ch = str(self.mms_labels[int(sp.token)])
                        char_spans.append(
                            CharSpan(
                                char=ch,
                                start_sec=float(sp.start) * sec_per_frame,
                                end_sec=float(sp.end) * sec_per_frame,
                                score=float(sp.score),
                            )
                        )

                phonemes, word_spans, raw_stats = project_char_spans_to_ipa(
                    words,
                    char_spans,
                    duration_sec,
                    frame_sec=sec_per_frame,
                )

                # 2. 100 Hz F0 via torchfcpe + frame-aligned RMS
                n_f0_frames = max(1, int(round(duration_sec / F0_HOP_SEC)))
                with torch.inference_mode():
                    f0_t = self.fcpe_model.infer(
                        wav_16k_dev.unsqueeze(-1),  # [1, N_16k, 1]
                        sr=self.mms_sr,
                        decoder_mode="local_argmax",
                        threshold=0.006,
                        f0_min=50.0,
                        f0_max=1100.0,
                        interp_uv=False,
                        output_interp_target_length=n_f0_frames,
                    )
                f0_hz = f0_t.reshape(-1).detach().cpu().numpy().astype(np.float32)
                if len(f0_hz) != n_f0_frames:
                    # Exact length safety guard
                    xp = np.linspace(0.0, 1.0, len(f0_hz))
                    f0_hz = np.interp(np.linspace(0.0, 1.0, n_f0_frames), xp, f0_hz).astype(np.float32)
                f0_hz = np.where(np.isfinite(f0_hz) & (f0_hz >= 45.0), f0_hz, 0.0).astype(np.float32)
                rms = _compute_frame_rms(mono, sr, n_f0_frames, hop_sec=F0_HOP_SEC)

                quality = evaluate_alignment_quality(
                    raw_stats=raw_stats,
                    word_spans=word_spans,
                    f0_hz=f0_hz.tolist(),
                )

                npz_arrays[f"{clip_id}__f0"] = f0_hz
                npz_arrays[f"{clip_id}__rms"] = rms

                base_entry.update(
                    {
                        "ipa_text": " ".join(w.ipa for w in words),
                        "n_f0_frames": n_f0_frames,
                        "phonemes": [p.to_dict() for p in phonemes],
                        "words": [w.to_dict() for w in word_spans],
                        "quality": quality.to_dict(),
                    }
                )
                if quality.ok:
                    n_ok += 1
            except Exception as exc:
                n_err += 1
                base_entry.update(
                    {
                        "ipa_text": "",
                        "n_f0_frames": 0,
                        "phonemes": [],
                        "words": [],
                        "quality": {
                            "mean_score": 0.0,
                            "min_word_score": 0.0,
                            "speech_coverage": 0.0,
                            "collapsed_ratio": 1.0,
                            "voiced_ratio": 0.0,
                            "median_f0_hz": 0.0,
                            "p5_f0_hz": 0.0,
                            "p95_f0_hz": 0.0,
                            "ok": False,
                            "reject_reasons": [f"exception:{type(exc).__name__}"],
                            "error_detail": str(exc)[:300],
                        },
                    }
                )

            out_records.append(base_entry)

        # Atomic shard commit (npz + jsonl)
        tmp_npz = f0_npz.with_suffix(".tmp.npz")
        np.savez_compressed(str(tmp_npz), **npz_arrays)
        tmp_npz.replace(f0_npz)

        tmp_jsonl = shard_jsonl.with_suffix(".tmp.jsonl")
        with tmp_jsonl.open("w", encoding="utf-8") as fh:
            for item in out_records:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
        tmp_jsonl.replace(shard_jsonl)
        vol.commit()

        elapsed = round(time.time() - t0, 2)
        print(
            f"[shard {shard_idx:03d}] Done {len(out_records)} clips in {elapsed}s "
            f"(ok={n_ok}, err={n_err})",
            flush=True,
        )
        return {
            "shard_idx": shard_idx,
            "count": len(out_records),
            "ok": n_ok,
            "errors": n_err,
            "elapsed_sec": elapsed,
            "skipped": False,
        }


@app.function(image=cpu_image, volumes={VOL_MOUNT: vol}, cpu=2, memory=8192, timeout=1800)
def merge_finnish_alignment(out_dir_str: str, num_shards: int) -> dict[str, Any]:
    """Merge per-shard JSONL outputs into `manifest.jsonl`, `vocab.json`, and `summary.json`."""
    from engine.training.alignment import build_finnish_ipa_vocab, summarize_alignment_records

    vol.reload()
    out_root = Path(out_dir_str)
    all_records: list[dict[str, Any]] = []
    for s_idx in range(num_shards):
        sp = out_root / "shards" / f"shard_{s_idx:03d}.jsonl"
        if not sp.is_file():
            raise FileNotFoundError(f"Missing expected shard file: {sp}")
        for raw_line in sp.read_text(encoding="utf-8").splitlines():
            if raw_line.strip():
                all_records.append(json.loads(raw_line))

    manifest_p = out_root / "manifest.jsonl"
    tmp_manifest = manifest_p.with_suffix(".tmp.jsonl")
    with tmp_manifest.open("w", encoding="utf-8") as fh:
        for rec in all_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp_manifest.replace(manifest_p)

    vocab_p = out_root / "vocab.json"
    vocab_p.write_text(json.dumps(build_finnish_ipa_vocab(), indent=2, ensure_ascii=False), encoding="utf-8")

    summary = summarize_alignment_records(all_records)
    summary["output_dir"] = str(out_root)
    summary["num_shards"] = num_shards

    # Attach 3 human-readable sample clips for immediate sanity inspection
    samples: list[dict[str, Any]] = []
    for rec in all_records:
        if len(samples) >= 3:
            break
        if (rec.get("quality") or {}).get("ok"):
            samples.append(
                {
                    "id": rec["id"],
                    "source": rec["source"],
                    "duration_sec": rec["duration_sec"],
                    "text": rec["text"],
                    "ipa_text": rec["ipa_text"],
                    "quality": rec["quality"],
                    "first_5_words": (rec.get("words") or [])[:5],
                    "first_10_phonemes": (rec.get("phonemes") or [])[:10],
                }
            )
    summary["samples"] = samples

    summary_p = out_root / "summary.json"
    summary_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    vol.commit()
    return summary


@app.local_entrypoint()
def main(
    limit: int = 0,
    shard_size: int = 500,
    out_name: str = "",
    force: bool = False,
) -> None:
    """Run sharded Finnish forced alignment + FCPE F0 extraction on Modal L4 GPUs."""
    t_start = time.time()
    records = load_finnish_manifest.remote(limit=limit)
    if not records:
        raise RuntimeError("Loaded 0 records from /vol/finnish_vocal_hq/manifest.jsonl")

    eff_out_name = out_name.strip() or (
        f"finnish_vocal_hq_smoke_{limit}" if limit > 0 else "finnish_vocal_hq"
    )
    out_dir_str = f"{VOL_MOUNT}/aligned/{eff_out_name}"
    eff_shard_size = max(1, int(shard_size))
    chunks = [records[i : i + eff_shard_size] for i in range(0, len(records), eff_shard_size)]
    print(
        f"[modal_align] Aligning {len(records)} clips across {len(chunks)} shard(s) -> {out_dir_str}",
        flush=True,
    )

    aligner = FinnishAligner()
    shard_indices = list(range(len(chunks)))
    out_dirs = [out_dir_str] * len(chunks)
    forces = [force] * len(chunks)

    shard_results = list(aligner.align_shard.map(shard_indices, chunks, out_dirs, forces))
    summary = merge_finnish_alignment.remote(out_dir_str=out_dir_str, num_shards=len(chunks))
    summary["wall_elapsed_sec"] = round(time.time() - t_start, 2)
    summary["shard_results"] = shard_results

    print(json.dumps(summary, indent=2, ensure_ascii=False))
