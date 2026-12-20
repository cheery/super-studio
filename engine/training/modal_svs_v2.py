#!/usr/bin/env python3
"""Modal.com Pipeline for SVS 2.0 `v2` — GTSinger Human-Singing Fine-Tune & Flow-Matching Expression (Spec 010).

Stages:
  1. `--stage preprocess_gtsinger` (4x L4 parallel, ~5 min, ~$0.30):
       Caches 48 kHz dry studio singing from `/vol/gtsinger` (English, German, Italian, Spanish;
       excludes `Paired_Speech_Group` & `Pharyngeal`) to `/vol/svs_cache/gtsinger_v2` with exact
       BigVGAN-v2 128-mels, `torchfcpe` F0, zero-pollution `FINNISH_IPA_VOCAB` + `loss_mask`,
       and human-annotated score MIDI features (`score_cond [T, 9]`, `score_hz [T]`).
  2. `--stage train_flow_expr` (1x L4, ~12 min, ~$0.16):
       Trains `FlowF0ExpressionPredictor` (7.4M OT-CFM) + `FlowDurationPredictor` (2.0M OT-CFM)
       on 100% singing (GTSinger + Finnish Stage 5) -> `/vol/runs/finnish_svs_v2/expression/flow_expr_v2.pt`.
  3. `--stage train_svs_v2` (1x L40S, ~33 min, ~$1.07):
       Fine-tunes `finnish_svs_v1/best/model.pt` (step 35,000, val_loss=0.1949) for 12,000 steps
       with stratified 45% Finnish singing / 30% GTSinger human singing (masked foreign phones) /
       25% Finnish HQ speech -> `/vol/runs/finnish_svs_v2/{best,final,checkpoints}`.
  4. `--stage eval_v2` (1x L4, ~2 min, ~$0.03):
       Evaluates `v2` + `flow_expr_v2` on our 4 fixed Finnish singing benchmarks (Whisper CER + FCPE pitch).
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

APP_NAME = "super-studio-finnish-svs-v2"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
BIGVGAN_ROOT = "/opt/BigVGAN"

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Identical layer spec to `modal_svs_train.py` -> instant cached container reuse!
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


def _strip_accents_for_mms(word: str) -> str:
    """Normalize Latin letters to MMS_FA dictionary characters (keeping a-z only)."""
    w = unicodedata.normalize("NFKD", word.lower())
    w = "".join(c for c in w if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", w)


# ---------------------------------------------------------------------------
# Stage 1: Sharded 4x L4 Pre-Caching of GTSinger 48 kHz Real Human Singing
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=24576, timeout=3600)
def preprocess_gtsinger_shard(
    shard_id: int,
    clip_records: list[dict[str, str]],
    cache_name: str = "gtsinger_v2",
) -> dict[str, Any]:
    """Process one shard of GTSinger WAV+JSON pairs into BigVGAN-v2 mels, FCPE F0, IPA+loss_mask & score MIDI."""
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
        build_score_frame_features,
        extract_gtsinger_english_phonemes,
        extract_gtsinger_note_events,
        extract_note_events_from_f0,
        map_latin_char_spans_to_finnish_ipa,
        rasterize_loss_mask,
    )

    t0 = time.time()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    mel_basis = build_slaney_mel_basis().to(device)
    hann_win = torch.hann_window(SVS_WIN_SIZE, device=device)

    fcpe = spawn_bundled_infer_model(device=str(device))

    # Load MMS_FA lazily only if shard contains Italian/Spanish/German clips
    mms_bundle = None
    mms_model = None
    mms_labels = None
    mms_dict: dict[str, int] = {}
    mms_aligner = None
    mms_sr = 16000

    def _ensure_mms() -> None:
        nonlocal mms_bundle, mms_model, mms_labels, mms_dict, mms_aligner, mms_sr
        if mms_model is not None:
            return
        mms_bundle = torchaudio.pipelines.MMS_FA
        mms_model = mms_bundle.get_model().to(device).eval()
        mms_labels = mms_bundle.get_labels()
        mms_dict = mms_bundle.get_dict()
        mms_aligner = mms_bundle.get_aligner()
        mms_sr = int(mms_bundle.sample_rate)

    out_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    out_root.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    errors = 0
    lang_counts: dict[str, int] = {}
    method_counts: dict[str, int] = {}
    val_count = 0

    for idx, rec in enumerate(clip_records):
        wav_p = Path(rec["wav_path"])
        json_p = Path(rec["json_path"])
        lang = rec["lang"]
        method = rec["singing_method"]
        speaker_id = rec["speaker_id"]
        rel_id = rec["clip_id"]
        split = rec["split"]

        try:
            meta = json.loads(json_p.read_text(encoding="utf-8"))
            if not isinstance(meta, list) or not meta:
                errors += 1
                continue

            wav_np, sr = sf.read(str(wav_p), dtype="float32", always_2d=False)
            if wav_np.ndim > 1:
                wav_np = wav_np.mean(axis=1)
            dur_sec = float(len(wav_np)) / float(sr)
            if dur_sec < 1.2 or dur_sec > 24.0:
                continue

            # Peak normalize cleanly to -1 dBFS (matches v1 cache hygiene)
            peak = float(np.max(np.abs(wav_np))) if len(wav_np) else 0.0
            if peak < 1e-4:
                continue
            wav_np = wav_np * (0.89 / peak)

            # 1. 44.1 kHz BigVGAN-v2 128-bin mel
            wav_t = torch.from_numpy(wav_np).unsqueeze(0).to(device)
            if sr != SVS_SAMPLE_RATE:
                wav_44k = torchaudio.functional.resample(wav_t, sr, SVS_SAMPLE_RATE).clamp(-1.0, 1.0)
            else:
                wav_44k = wav_t.clamp(-1.0, 1.0)
            with torch.inference_mode():
                mel = extract_bigvgan_mel(
                    wav_44k, mel_basis=mel_basis, hann_window=hann_win, n_fft=SVS_N_FFT, win_size=SVS_WIN_SIZE
                )[0]  # [T, 128]
            n_frames = int(mel.shape[0])
            if n_frames < 80:
                continue

            # 2. 16 kHz torchfcpe 100 Hz F0 + RMS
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
            # Compute 100 Hz RMS
            hop_16k = 160
            n_rms = max(1, len(wav_16k[0]) // hop_16k)
            w16_np = wav_16k[0].detach().cpu().numpy()
            rms_vals = np.array(
                [
                    float(np.sqrt(np.mean(w16_np[i * hop_16k : (i + 1) * hop_16k] ** 2) + 1e-10))
                    for i in range(n_rms)
                ],
                dtype=np.float32,
            )
            rms_peak = float(np.percentile(rms_vals, 98)) if len(rms_vals) else 1.0
            rms_norm = np.clip(rms_vals / max(rms_peak, 1e-4), 0.0, 1.0)

            # 3. Phoneme timeline + acoustic loss_mask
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
                    w_ids: list[int] = []
                    w_orig: list[str] = []
                    for ch in clean_orig:
                        if ch == "ß":
                            norm_c = "s"
                        else:
                            norm_c = _strip_accents_for_mms(ch)
                        if len(norm_c) == 1 and norm_c in mms_dict:
                            w_ids.append(mms_dict[norm_c])
                            w_orig.append(ch)
                    if w_ids:
                        mms_tokens.append(w_ids)
                        orig_chars.extend(w_orig)

                if not mms_tokens:
                    errors += 1
                    continue

                with torch.inference_mode():
                    emissions, _ = mms_model(wav_16k)
                    emission = torch.log_softmax(emissions[0], dim=-1)
                ratio = dur_sec / float(max(1, emission.shape[0]))
                token_spans_list = mms_aligner(emission.cpu(), mms_tokens)
                char_spans: list[dict[str, Any]] = []
                flat_idx = 0
                for word_spans in token_spans_list:
                    for sp in word_spans:
                        ch_orig = orig_chars[flat_idx] if flat_idx < len(orig_chars) else ""
                        flat_idx += 1
                        s0 = float(sp.start) * ratio
                        s1 = float(sp.end) * ratio
                        # Expand 1-frame MMS spikes cleanly to neighboring boundary
                        char_spans.append({"char": ch_orig, "start_sec": s0, "end_sec": max(s0 + 0.02, s1)})

                # Expand adjacent character spans inside words to remove CTC blank gaps (< 0.25s)
                for k in range(len(char_spans) - 1):
                    gap = char_spans[k + 1]["start_sec"] - char_spans[k]["end_sec"]
                    if 0.0 < gap < 0.25:
                        char_spans[k]["end_sec"] = char_spans[k + 1]["start_sec"]

                phonemes = map_latin_char_spans_to_finnish_ipa(char_spans, lang, dur_sec)

            # 4. Rasterize to 86.13 Hz grid + loss_mask
            feats = rasterize_aligned_clip(
                phonemes,
                dur_sec,
                f0_hz=f0_np,
                rms=rms_norm,
                f0_hop_sec=0.010,
                target_frames=n_frames,
            )
            loss_mask = rasterize_loss_mask(phonemes, n_frames, hop_sec=SVS_HOP_SEC)
            # Require at least 45% valid mapped frames for acoustic training
            valid_frac = float(loss_mask.mean())
            if valid_frac < 0.45:
                continue

            # 5. Extract ground-truth score MIDI events -> exact 9-ch score_cond + score_hz
            note_events = extract_gtsinger_note_events(meta)
            if not note_events:
                note_events = extract_note_events_from_f0(feats.f0_hz, hop_sec=SVS_HOP_SEC)
            score_cond, score_hz = build_score_frame_features(note_events, n_frames, hop_sec=SVS_HOP_SEC)

            log2_f0_norm, uv_mask = f0_hz_to_log2_norm(feats.f0_hz)

            # Compact phoneme span summary for FlowDurationPredictor (for English ARPAbet + aligned singing)
            ph_seq = [
                (int(sp["ipa"] if isinstance(sp["ipa"], int) else 0), float(sp["start_sec"]), float(sp["end_sec"]))
                for sp in []
            ]
            # Store phoneme spans compactly as (ipa_id, start_sec, end_sec, loss_valid)
            from engine.training.alignment import FINNISH_IPA_VOCAB

            ph_spans_compact = [
                (
                    int(FINNISH_IPA_VOCAB.get(str(sp["ipa"]), 0)),
                    round(float(sp["start_sec"]), 4),
                    round(float(sp["end_sec"]), 4),
                    1 if bool(sp.get("loss_valid", True)) else 0,
                )
                for sp in phonemes
            ]

            items.append(
                {
                    "clip_id": rel_id,
                    "source": "gtsinger",
                    "lang": lang,
                    "singing_method": method,
                    "speaker_id": speaker_id,
                    "split": split,
                    "mode_id": 1,  # singing
                    "duration_sec": round(dur_sec, 4),
                    "n_frames": n_frames,
                    "mel": mel.detach().cpu().to(torch.float16),
                    "ph_ids": torch.from_numpy(feats.ph_ids).to(torch.uint8),
                    "ph_rel_pos": torch.from_numpy(feats.ph_rel_pos).to(torch.float16),
                    "ph_log_dur": torch.from_numpy(feats.ph_log_dur).to(torch.float16),
                    "log2_f0_norm": torch.from_numpy(log2_f0_norm).to(torch.float16),
                    "f0_hz": torch.from_numpy(feats.f0_hz).to(torch.float16),
                    "uv_mask": torch.from_numpy(uv_mask).to(torch.float16),
                    "energy": torch.from_numpy(feats.energy).to(torch.float16),
                    "loss_mask": torch.from_numpy(loss_mask).to(torch.float16),
                    "score_cond": torch.from_numpy(score_cond).to(torch.float16),
                    "score_hz": torch.from_numpy(score_hz).to(torch.float16),
                    "ph_spans": ph_spans_compact,
                    "note_events": note_events,
                }
            )
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
            method_counts[method] = method_counts.get(method, 0) + 1
            if split == "val":
                val_count += 1

            if (idx + 1) % 250 == 0:
                print(
                    f"[gtsinger shard {shard_id}] {idx + 1}/{len(clip_records)} processed, kept={len(items)}, err={errors}",
                    flush=True,
                )
        except Exception as exc:
            errors += 1
            if errors <= 5:
                print(f"[gtsinger shard {shard_id}] error on {rel_id}: {exc}", flush=True)

    shard_name = f"shard_{shard_id:04d}.pt"
    torch.save(items, out_root / shard_name)
    vol.commit()
    return {
        "shard": shard_name,
        "kept": len(items),
        "val": val_count,
        "errors": errors,
        "lang_counts": lang_counts,
        "method_counts": method_counts,
        "elapsed_sec": round(time.time() - t0, 1),
    }


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, cpu=4, memory=8192, timeout=1800)
def preprocess_gtsinger(
    cache_name: str = "gtsinger_v2",
    num_shards: int = 4,
    limit: int = 0,
    seed: int = 606,
    force: bool = False,
) -> dict[str, Any]:
    """Scan `/vol/gtsinger`, filter hygiene, fan out across `num_shards` L4 workers, and write manifest."""
    from engine.training.gtsinger_prep import classify_gtsinger_clip

    t0 = time.time()
    out_root = Path(VOL_MOUNT) / "svs_cache" / cache_name
    manifest_p = out_root / "cache_manifest.json"
    if manifest_p.is_file() and not force:
        existing = json.loads(manifest_p.read_text(encoding="utf-8"))
        print(f"[preprocess_gtsinger] Cache {cache_name!r} already ready ({existing.get('total_clips')} clips).", flush=True)
        return existing

    gt_root = Path(VOL_MOUNT) / "gtsinger"
    records: list[dict[str, str]] = []
    rejected: dict[str, int] = {}

    for wav_p in sorted(gt_root.rglob("*.wav")):
        rel = str(wav_p.relative_to(gt_root))
        json_p = wav_p.with_suffix(".json")
        if not json_p.is_file():
            rejected["missing_json"] = rejected.get("missing_json", 0) + 1
            continue
        try:
            meta = json.loads(json_p.read_text(encoding="utf-8"))
        except Exception:
            rejected["bad_json"] = rejected.get("bad_json", 0) + 1
            continue

        ok, lang_or_reason, method = classify_gtsinger_clip(rel, meta)
        if not ok:
            rejected[lang_or_reason] = rejected.get(lang_or_reason, 0) + 1
            continue

        parts = rel.split("/")
        speaker_id = f"gt_{parts[1]}" if len(parts) > 1 else f"gt_{lang_or_reason}"
        records.append(
            {
                "clip_id": rel.replace("/", "__").removesuffix(".wav"),
                "wav_path": str(wav_p),
                "json_path": str(json_p),
                "lang": lang_or_reason,
                "singing_method": method,
                "speaker_id": speaker_id,
            }
        )

    rng = random.Random(seed)
    rng.shuffle(records)
    if limit > 0:
        records = records[:limit]

    # 5% deterministic val split by song folder (no song leakage)
    for rec in records:
        song_key = "__".join(rec["clip_id"].split("__")[:4])
        rec["split"] = "val" if (hash(song_key) % 20 == 0) else "train"

    print(
        f"[preprocess_gtsinger] Accepted {len(records)} studio singing clips (rejected={rejected}); launching {num_shards} L4 shards...",
        flush=True,
    )

    chunks: list[list[dict[str, str]]] = [[] for _ in range(num_shards)]
    for i, rec in enumerate(records):
        chunks[i % num_shards].append(rec)

    handles = [
        preprocess_gtsinger_shard.spawn(sid, chunk, cache_name)
        for sid, chunk in enumerate(chunks)
        if chunk
    ]
    results = [h.get() for h in handles]

    total_kept = sum(r["kept"] for r in results)
    total_val = sum(r["val"] for r in results)
    total_err = sum(r["errors"] for r in results)
    lang_totals: dict[str, int] = {}
    method_totals: dict[str, int] = {}
    for r in results:
        for k, v in r["lang_counts"].items():
            lang_totals[k] = lang_totals.get(k, 0) + v
        for k, v in r["method_counts"].items():
            method_totals[k] = method_totals.get(k, 0) + v

    manifest = {
        "cache_name": cache_name,
        "total_clips": total_kept,
        "train_clips": total_kept - total_val,
        "val_clips": total_val,
        "errors": total_err,
        "rejected": rejected,
        "lang_counts": lang_totals,
        "method_counts": method_totals,
        "shards": [r["shard"] for r in results],
        "elapsed_sec": round(time.time() - t0, 1),
    }
    out_root.mkdir(parents=True, exist_ok=True)
    manifest_p.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    vol.commit()
    print(f"[preprocess_gtsinger] DONE: {json.dumps(manifest)}", flush=True)
    return manifest


# ---------------------------------------------------------------------------
# Stage 2: Train Flow-Matching F0 + Phoneme-Duration Expression (1x L4)
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=32768, timeout=3600)
def train_flow_expression(
    run_name: str = "finnish_svs_v2",
    fi_cache_name: str = "fi_svs_v1",
    gt_cache_name: str = "gtsinger_v2",
    f0_steps: int = 15000,
    dur_steps: int = 5000,
    batch_size: int = 32,
    lr: float = 3e-4,
    seed: int = 606,
) -> dict[str, Any]:
    """Train `FlowF0ExpressionPredictor` (7.4M) + `FlowDurationPredictor` (2.0M) on 100% singing."""
    import numpy as np
    import torch

    from engine.svs_flow_expression import (
        FlowDurationConfig,
        FlowDurationPredictor,
        FlowF0Config,
        FlowF0ExpressionPredictor,
    )
    from engine.svs_planner import SVS_HOP_SEC
    from engine.training.alignment import FINNISH_IPA_TOKENS, FINNISH_IPA_VOCAB, SIL_TOKEN, SP_TOKEN
    from engine.training.gtsinger_prep import build_score_frame_features, extract_note_events_from_f0

    t0 = time.time()
    random.seed(seed)
    torch.manual_seed(seed)
    vol.reload()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    # 1. Load 100% singing clips (GTSinger + Finnish Stage 5 singing)
    f0_train: list[dict[str, Any]] = []
    f0_val: list[dict[str, Any]] = []
    dur_train: list[dict[str, torch.Tensor]] = []
    dur_val: list[dict[str, torch.Tensor]] = []

    vowel_ids = {
        FINNISH_IPA_VOCAB[t]
        for t in FINNISH_IPA_TOKENS
        if any(v in t for v in ("ɑ", "e", "i", "o", "u", "y", "æ", "ø"))
    }
    long_ids = {FINNISH_IPA_VOCAB[t] for t in FINNISH_IPA_TOKENS if "ː" in t}
    sil_sp_ids = {FINNISH_IPA_VOCAB[SIL_TOKEN], FINNISH_IPA_VOCAB[SP_TOKEN], 0}

    def _build_dur_sample(ph_spans: list[tuple[int, float, float, int]], note_events: list[dict[str, float]]) -> dict[str, torch.Tensor] | None:
        # Group non-silence phonemes into their enclosing note to compute beat-locked rule vs actual log ratio
        if len(ph_spans) < 4 or not note_events:
            return None
        ph_ids_l: list[int] = []
        feats_l: list[list[float]] = []
        ratios_l: list[float] = []

        for ne_idx, ne in enumerate(note_events):
            n0, n1, pitch = float(ne["start_sec"]), float(ne["end_sec"]), float(ne["pitch"])
            ndur = max(0.04, n1 - n0)
            prev_gap = max(0.0, n0 - float(note_events[ne_idx - 1]["end_sec"])) if ne_idx > 0 else 0.5
            # Collect phonemes whose midpoint falls inside [n0, n1]
            in_note = [
                sp for sp in ph_spans
                if sp[0] not in sil_sp_ids and sp[3] == 1 and n0 <= 0.5 * (sp[1] + sp[2]) <= n1
            ]
            if len(in_note) < 2:
                continue
            # Simple class-based rule duration baseline inside this note
            weights = []
            for pid, s0, s1, _ in in_note:
                if pid in vowel_ids:
                    weights.append(2.8 if pid in long_ids else 2.0)
                else:
                    weights.append(0.85 if pid in long_ids else 0.55)
            w_sum = sum(weights) + 1e-6
            actual_total = sum(max(0.015, sp[2] - sp[1]) for sp in in_note)
            if actual_total < 0.04:
                continue

            m = len(in_note)
            for k, (pid, s0, s1, _) in enumerate(in_note):
                act_d = max(0.015, s1 - s0)
                rule_d = actual_total * (weights[k] / w_sum)
                lr_val = max(-0.65, min(0.65, math.log((act_d + 0.01) / (rule_d + 0.01))))
                is_v = 1.0 if pid in vowel_ids else 0.0
                is_l = 1.0 if pid in long_ids else 0.0
                is_on = 1.0 if (k == 0 and is_v < 0.5) else 0.0
                is_co = 1.0 if (k == m - 1 and is_v < 0.5) else 0.0
                ph_ids_l.append(pid)
                feats_l.append(
                    [
                        is_v,
                        is_l,
                        is_on,
                        is_co,
                        math.log(max(0.02, rule_d)),
                        math.log(ndur),
                        float(k) / float(max(1, m - 1)),
                        math.log(min(2.0, prev_gap) + 0.02),
                        (pitch - 60.0) / 12.0,
                    ]
                )
                ratios_l.append(lr_val)

        if len(ph_ids_l) < 6:
            return None
        return {
            "ph_ids": torch.tensor(ph_ids_l[:256], dtype=torch.long),
            "ph_feats": torch.tensor(feats_l[:256], dtype=torch.float32),
            "target_log_ratio": torch.tensor(ratios_l[:256], dtype=torch.float32),
        }

    # Load GTSinger cache
    gt_root = Path(VOL_MOUNT) / "svs_cache" / gt_cache_name
    gt_manifest = json.loads((gt_root / "cache_manifest.json").read_text(encoding="utf-8"))
    gt_loaded = 0
    for s_name in gt_manifest["shards"]:
        shard = torch.load(gt_root / s_name, map_location="cpu", weights_only=False)
        for it in shard:
            f0_hz = it["f0_hz"].float().numpy()
            score_hz = it["score_hz"].float().numpy()
            uv = it["uv_mask"].float().numpy()
            valid = (uv > 0.5) & (f0_hz > 40.0) & (score_hz > 40.0)
            if int(valid.sum()) < 25:
                continue
            res_st = np.zeros_like(f0_hz, dtype=np.float32)
            res_st[valid] = 12.0 * np.log2(f0_hz[valid] / score_hz[valid])
            res_st = np.clip(res_st, -3.0, 3.0)
            sample = {
                "ph_ids": it["ph_ids"].to(torch.long),
                "score_cond": it["score_cond"].float(),
                "target_f0_res_st": torch.from_numpy(res_st),
                "target_uv": torch.from_numpy((uv > 0.5).astype(np.float32)),
                "weight": 1.0 if it.get("singing_method") == "pop" else 0.4,
            }
            if it["split"] == "val":
                f0_val.append(sample)
            else:
                f0_train.append(sample)
            gt_loaded += 1

            ds = _build_dur_sample(it.get("ph_spans", []), it.get("note_events", []))
            if ds is not None:
                (dur_val if it["split"] == "val" else dur_train).append(ds)

    # Load Finnish Stage 5 singing clips from v1 cache (mode_id == 1)
    fi_root = Path(VOL_MOUNT) / "svs_cache" / fi_cache_name
    fi_manifest = json.loads((fi_root / "cache_manifest.json").read_text(encoding="utf-8"))
    fi_loaded = 0
    for s_name in fi_manifest["shards"]:
        shard = torch.load(fi_root / s_name, map_location="cpu", weights_only=False)
        for it in shard:
            if int(it["mode_id"]) != 1:
                continue
            log2_f0 = it["log2_f0_norm"].float().numpy()
            uv = it["uv_mask"].float().numpy()
            # Recover Hz from log2_f0_norm = (log2(hz) - log2(220)) / 2.0 (see svs_planner.py)
            f0_hz = np.where(uv > 0.5, 220.0 * (2.0 ** (log2_f0 * 2.0)), 0.0).astype(np.float32)
            note_events = extract_note_events_from_f0(f0_hz, hop_sec=SVS_HOP_SEC)
            if len(note_events) < 2:
                continue
            score_cond, score_hz = build_score_frame_features(note_events, int(it["n_frames"]), hop_sec=SVS_HOP_SEC)
            valid = (uv > 0.5) & (f0_hz > 40.0) & (score_hz > 40.0)
            if int(valid.sum()) < 25:
                continue
            res_st = np.zeros_like(f0_hz, dtype=np.float32)
            res_st[valid] = 12.0 * np.log2(f0_hz[valid] / score_hz[valid])
            res_st = np.clip(res_st, -3.0, 3.0)
            sample = {
                "ph_ids": it["ph_ids"].to(torch.long),
                "score_cond": torch.from_numpy(score_cond),
                "target_f0_res_st": torch.from_numpy(res_st),
                "target_uv": torch.from_numpy((uv > 0.5).astype(np.float32)),
                "weight": 1.6,  # slightly upweight native Finnish singing phrasing
            }
            if it["split"] == "val":
                f0_val.append(sample)
            else:
                f0_train.append(sample)
            fi_loaded += 1

    print(
        f"[train_flow_expr] Singing corpus ready: gt={gt_loaded}, fi_sing={fi_loaded} "
        f"(f0_train={len(f0_train)}, f0_val={len(f0_val)}; dur_train={len(dur_train)}, dur_val={len(dur_val)})",
        flush=True,
    )

    # 2. Train FlowF0ExpressionPredictor (OT-CFM)
    f0_cfg = FlowF0Config.default()
    f0_model = FlowF0ExpressionPredictor(f0_cfg).to(device)
    f0_ema = copy.deepcopy(f0_model).eval()
    f0_opt = torch.optim.AdamW(f0_model.parameters(), lr=lr, betas=(0.9, 0.98), weight_decay=0.01)
    f0_weights = [s["weight"] for s in f0_train]

    def _collate_f0(items_b: list[dict[str, Any]], max_len: int = 512) -> dict[str, torch.Tensor]:
        B = len(items_b)
        crops = []
        max_T = 0
        for s in items_b:
            T = int(s["ph_ids"].shape[0])
            s0 = random.randint(0, T - max_len) if T > max_len else 0
            s1 = min(T, s0 + max_len)
            max_T = max(max_T, s1 - s0)
            crops.append((s, s0, s1))
        out = {
            "ph_ids": torch.zeros((B, max_T), dtype=torch.long),
            "score_cond": torch.zeros((B, max_T, f0_cfg.score_cond_dim), dtype=torch.float32),
            "target_f0_res_st": torch.zeros((B, max_T), dtype=torch.float32),
            "target_uv": torch.zeros((B, max_T), dtype=torch.float32),
            "frame_mask": torch.zeros((B, max_T), dtype=torch.float32),
        }
        for i, (s, s0, s1) in enumerate(crops):
            L = s1 - s0
            out["ph_ids"][i, :L] = s["ph_ids"][s0:s1]
            out["score_cond"][i, :L] = s["score_cond"][s0:s1]
            out["target_f0_res_st"][i, :L] = s["target_f0_res_st"][s0:s1]
            out["target_uv"][i, :L] = s["target_uv"][s0:s1]
            out["frame_mask"][i, :L] = 1.0
        return {k: v.to(device, non_blocking=True) for k, v in out.items()}

    f0_model.train()
    for step in range(1, f0_steps + 1):
        if step <= 400:
            cur_lr = lr * float(step) / 400.0
        else:
            prog = float(step - 400) / float(max(1, f0_steps - 400))
            cur_lr = 1.5e-5 + 0.5 * (lr - 1.5e-5) * (1.0 + math.cos(math.pi * prog))
        for pg in f0_opt.param_groups:
            pg["lr"] = cur_lr

        batch = _collate_f0(random.choices(f0_train, weights=f0_weights, k=batch_size))
        with torch.amp.autocast("cuda", dtype=dtype):
            losses = f0_model.compute_cfm_loss(
                target_f0_res_st=batch["target_f0_res_st"],
                target_uv=batch["target_uv"],
                ph_ids=batch["ph_ids"],
                score_cond=batch["score_cond"],
                frame_mask=batch["frame_mask"],
                cfg_drop_prob=0.15,
            )
        f0_opt.zero_grad(set_to_none=True)
        losses["loss"].backward()
        torch.nn.utils.clip_grad_norm_(f0_model.parameters(), 1.0)
        f0_opt.step()

        decay = min(0.999, (1.0 + step) / (10.0 + step))
        with torch.no_grad():
            for ep, p in zip(f0_ema.parameters(), f0_model.parameters()):
                ep.mul_(decay).add_(p.detach(), alpha=1.0 - decay)

        if step % 1500 == 0 or step == f0_steps:
            print(
                f"[flow_f0 {step:05d}/{f0_steps}] loss={float(losses['loss']):.4f} "
                f"(f0={float(losses['f0_loss']):.4f} uv={float(losses['uv_loss']):.4f} drv={float(losses['deriv_loss']):.4f})",
                flush=True,
            )

    # Validate FlowF0 vibrato std & note-center bias on val set
    f0_ema.eval()
    val_biases: list[float] = []
    val_stds: list[float] = []
    with torch.inference_mode():
        vb = _collate_f0(f0_val[:32], max_len=512)
        pred_res, _ = f0_ema.sample_expression(
            ph_ids=vb["ph_ids"],
            score_cond=vb["score_cond"],
            frame_mask=vb["frame_mask"],
            steps=16,
            cfg_scale=1.5,
            seed=42,
        )
        # Check sustained notes (note_dur_norm >= 0.14 => >= 0.35s)
        sust = (vb["frame_mask"] > 0.5) & (vb["score_cond"][..., 7] > 0.5) & (vb["score_cond"][..., 2] >= 0.14)
        for i in range(pred_res.shape[0]):
            vals = pred_res[i][sust[i]]
            if vals.numel() >= 20:
                val_biases.append(float(vals.mean().abs().item()) * 100.0)
                val_stds.append(float(vals.std().item()) * 100.0)
    mean_bias_c = round(float(np.mean(val_biases)) if val_biases else 0.0, 2)
    mean_std_c = round(float(np.mean(val_stds)) if val_stds else 0.0, 2)
    print(f"[flow_f0 val] sustained_note_bias={mean_bias_c}c, vibrato_expr_std={mean_std_c}c (target 15-55c, NOT flat 0!)", flush=True)

    # 3. Train FlowDurationPredictor (OT-CFM)
    dur_cfg = FlowDurationConfig.default()
    dur_model = FlowDurationPredictor(dur_cfg).to(device)
    dur_ema = copy.deepcopy(dur_model).eval()
    if len(dur_train) >= 32:
        dur_opt = torch.optim.AdamW(dur_model.parameters(), lr=lr, betas=(0.9, 0.98), weight_decay=0.01)

        def _collate_dur(items_b: list[dict[str, torch.Tensor]]) -> dict[str, torch.Tensor]:
            B = len(items_b)
            max_N = max(int(s["ph_ids"].shape[0]) for s in items_b)
            out = {
                "ph_ids": torch.zeros((B, max_N), dtype=torch.long),
                "ph_feats": torch.zeros((B, max_N, dur_cfg.feat_dim), dtype=torch.float32),
                "target_log_ratio": torch.zeros((B, max_N), dtype=torch.float32),
                "mask": torch.zeros((B, max_N), dtype=torch.float32),
            }
            for i, s in enumerate(items_b):
                N = int(s["ph_ids"].shape[0])
                out["ph_ids"][i, :N] = s["ph_ids"]
                out["ph_feats"][i, :N] = s["ph_feats"]
                out["target_log_ratio"][i, :N] = s["target_log_ratio"]
                out["mask"][i, :N] = 1.0
            return {k: v.to(device, non_blocking=True) for k, v in out.items()}

        dur_model.train()
        for step in range(1, dur_steps + 1):
            cur_lr = 1.5e-5 + 0.5 * (lr - 1.5e-5) * (1.0 + math.cos(math.pi * step / float(dur_steps)))
            for pg in dur_opt.param_groups:
                pg["lr"] = cur_lr
            db = _collate_dur(random.choices(dur_train, k=min(64, len(dur_train))))
            with torch.amp.autocast("cuda", dtype=dtype):
                dl = dur_model.compute_cfm_loss(
                    target_log_ratio=db["target_log_ratio"],
                    ph_ids=db["ph_ids"],
                    ph_feats=db["ph_feats"],
                    mask=db["mask"],
                    cfg_drop_prob=0.15,
                )
            dur_opt.zero_grad(set_to_none=True)
            dl["loss"].backward()
            torch.nn.utils.clip_grad_norm_(dur_model.parameters(), 1.0)
            dur_opt.step()

            decay = min(0.998, (1.0 + step) / (10.0 + step))
            with torch.no_grad():
                for ep, p in zip(dur_ema.parameters(), dur_model.parameters()):
                    ep.mul_(decay).add_(p.detach(), alpha=1.0 - decay)

            if step % 1000 == 0 or step == dur_steps:
                print(f"[flow_dur {step:04d}/{dur_steps}] loss={float(dl['loss']):.4f} (l1={float(dl['l1']):.4f})", flush=True)

    out_p = Path(VOL_MOUNT) / "runs" / run_name / "expression" / "flow_expr_v2.pt"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "format": "super-studio-svs-flow-expression-v2",
            "f0_config": f0_cfg.to_dict(),
            "f0_params": f0_ema.count_parameters(),
            "f0_state_dict": {k: v.detach().cpu() for k, v in f0_ema.state_dict().items()},
            "dur_config": dur_cfg.to_dict(),
            "dur_params": dur_ema.count_parameters(),
            "dur_state_dict": {k: v.detach().cpu() for k, v in dur_ema.state_dict().items()},
            "val_sustained_bias_cents": mean_bias_c,
            "val_vibrato_std_cents": mean_std_c,
            "train_clips_f0": len(f0_train),
            "train_clips_dur": len(dur_train),
        },
        out_p,
    )
    vol.commit()
    return {
        "checkpoint": str(out_p),
        "f0_params": f0_ema.count_parameters(),
        "dur_params": dur_ema.count_parameters(),
        "val_sustained_bias_cents": mean_bias_c,
        "val_vibrato_std_cents": mean_std_c,
        "elapsed_sec": round(time.time() - t0, 1),
    }


# ---------------------------------------------------------------------------
# Stage 3: `v2` Human-Singing Fine-Tune of 78.9M Acoustic Model (1x L40S)
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L40S", cpu=8, memory=49152, timeout=10800)
def train_svs_v2(
    run_name: str = "finnish_svs_v2",
    base_ckpt_rel: str = "runs/finnish_svs_v1/checkpoints/step_035000.pt",
    fi_cache_name: str = "fi_svs_v1",
    gt_cache_name: str = "gtsinger_v2",
    max_steps: int = 12000,
    batch_size: int = 32,
    lr: float = 8e-5,
    min_lr: float = 1e-5,
    warmup_steps: int = 500,
    max_crop_frames: int = 448,
    save_every: int = 4000,
    val_every: int = 2000,
    seed: int = 606,
) -> dict[str, Any]:
    """Fine-tune `v1` (step 35k) with stratified 45% FI singing + 30% GTSinger human singing + 25% FI speech."""
    import torch

    from engine.svs_model import FinnishSVSConfig, FinnishSVSModel
    from engine.svs_planner import SVS_HOP_SEC, sample_disjoint_ref_crop

    t0 = time.time()
    random.seed(seed)
    torch.manual_seed(seed)
    vol.reload()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    base_p = Path(VOL_MOUNT) / base_ckpt_rel
    if not base_p.is_file():
        raise FileNotFoundError(f"Base v1 checkpoint not found: {base_p}")
    base_ck = torch.load(base_p, map_location="cpu", weights_only=False)
    cfg = FinnishSVSConfig.from_dict(base_ck["config"])

    model = FinnishSVSModel(cfg).to(device)
    model.load_state_dict(base_ck["state_dict"], strict=True)
    ema_model = copy.deepcopy(model).eval()
    print(
        f"[train_svs_v2] Loaded base checkpoint {base_ckpt_rel} (step={base_ck.get('step')}, "
        f"mel_mean={float(model.mel_mean):.4f}, mel_std={float(model.mel_std):.4f})",
        flush=True,
    )

    # Load 3 stratified pools (keeping speaker index for zero-shot ref crops)
    fi_sing_tr: list[dict[str, Any]] = []
    fi_spch_tr: list[dict[str, Any]] = []
    fi_val: list[dict[str, Any]] = []
    gt_tr: list[dict[str, Any]] = []
    gt_tr_weights: list[float] = []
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
    for s_name in gt_manifest["shards"]:
        for it in torch.load(gt_root / s_name, map_location="cpu", weights_only=False):
            if it["split"] != "val":
                gt_tr.append(it)
                # Pop 3:1 over bel canto so timbre stays modern studio pop!
                gt_tr_weights.append(1.0 if it.get("singing_method") == "pop" else 0.33)
                by_speaker.setdefault(str(it["speaker_id"]), []).append(it)

    print(
        f"[train_svs_v2] Pools ready: fi_sing={len(fi_sing_tr)}, gt_human={len(gt_tr)}, "
        f"fi_spch={len(fi_spch_tr)}, fi_val={len(fi_val)}",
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

            # Sample timbre reference from same speaker (different clip preferred, else disjoint crop)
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
            "energy": torch.zeros((B, max_T), dtype=torch.float32),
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
            out["energy"][i, :L] = it["energy"][s0:s1].float()
            out["mode_id"][i] = int(it["mode_id"])
            out["frame_mask"][i, :L] = 1.0
            if "loss_mask" in it:
                out["loss_mask"][i, :L] = it["loss_mask"][s0:s1].float()
            else:
                out["loss_mask"][i, :L] = 1.0

            rm = refs[i]
            if rm.shape[0] > 0:
                R = int(rm.shape[0])
                out["ref_mel"][i, :R] = rm
                out["ref_mask"][i, :R] = 1.0

        return {k: v.to(device, non_blocking=True) for k, v in out.items()}

    # Stratified counts per batch of 32: 14 FI singing (~44%) + 10 GTSinger (~31%) + 8 FI speech (25%)
    n_fi_sing = max(1, int(round(batch_size * 0.44)))
    n_gt = max(1, int(round(batch_size * 0.31)))
    n_fi_spch = max(1, batch_size - n_fi_sing - n_gt)

    opt = torch.optim.AdamW(model.parameters(), lr=lr, betas=(0.9, 0.98), weight_decay=0.01)
    run_dir = Path(VOL_MOUNT) / "runs" / run_name
    ckpt_dir = run_dir / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    @torch.inference_mode()
    def _eval_val_loss() -> float:
        ema_model.eval()
        tot = 0.0
        n_b = 0
        # Deterministic Finnish validation subset (all singing val + first 128 speech val)
        val_sing = [x for x in fi_val if int(x["mode_id"]) == 1]
        val_spch = [x for x in fi_val if int(x["mode_id"]) == 0][:128]
        val_eval = val_sing + val_spch
        for off in range(0, len(val_eval), batch_size):
            b = _collate(val_eval[off : off + batch_size])
            with torch.amp.autocast("cuda", dtype=dtype):
                d = ema_model.compute_cfm_loss(
                    target_mel=b["mel"],
                    ph_ids=b["ph_ids"],
                    ph_rel_pos=b["ph_rel_pos"],
                    ph_log_dur=b["ph_log_dur"],
                    log2_f0_norm=b["log2_f0_norm"],
                    uv_mask=b["uv_mask"],
                    energy=b["energy"],
                    mode_id=b["mode_id"],
                    frame_mask=b["frame_mask"],
                    loss_mask=b["loss_mask"],
                    ref_mel=b["ref_mel"],
                    ref_mask=b["ref_mask"],
                    cfg_drop_prob=0.0,
                    energy_drop_prob=0.0,
                )
            tot += float(d["loss"].item())
            n_b += 1
        return tot / float(max(1, n_b))

    def _save_ckpt(path: Path, step_i: int, v_loss: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        torch.save(
            {
                "format": "super-studio-finnish-svs-v2",
                "config": cfg.to_dict(),
                "step": step_i,
                "val_loss": round(v_loss, 5),
                "base_checkpoint": base_ckpt_rel,
                "state_dict": {k: v.detach().cpu() for k, v in ema_model.state_dict().items()},
            },
            tmp,
        )
        tmp.replace(path)

    best_val = _eval_val_loss()
    print(f"[train_svs_v2] Initial Finnish val_loss (step 0 / v1 35k base) = {best_val:.4f}", flush=True)
    _save_ckpt(run_dir / "best" / "model.pt", 0, best_val)
    vol.commit()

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

        batch_items = (
            random.choices(fi_sing_tr, k=n_fi_sing)
            + random.choices(gt_tr, weights=gt_tr_weights, k=n_gt)
            + random.choices(fi_spch_tr, k=n_fi_spch)
        )
        b = _collate(batch_items)

        with torch.amp.autocast("cuda", dtype=dtype):
            losses = model.compute_cfm_loss(
                target_mel=b["mel"],
                ph_ids=b["ph_ids"],
                ph_rel_pos=b["ph_rel_pos"],
                ph_log_dur=b["ph_log_dur"],
                log2_f0_norm=b["log2_f0_norm"],
                uv_mask=b["uv_mask"],
                energy=b["energy"],
                mode_id=b["mode_id"],
                frame_mask=b["frame_mask"],
                loss_mask=b["loss_mask"],
                ref_mel=b["ref_mel"],
                ref_mask=b["ref_mask"],
                cfg_drop_prob=0.15,
                energy_drop_prob=0.30,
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
        if step % 200 == 0:
            avg_l = running_loss / 200.0
            sps = 200.0 / max(1e-3, time.time() - t_log)
            print(f"[v2 step {step:05d}/{max_steps}] loss={avg_l:.4f} lr={cur_lr:.2e} ({sps:.2f} steps/s)", flush=True)
            running_loss = 0.0
            t_log = time.time()

        if step % val_every == 0 or step == max_steps:
            v_loss = _eval_val_loss()
            tag = ""
            if v_loss < best_val:
                best_val = v_loss
                _save_ckpt(run_dir / "best" / "model.pt", step, v_loss)
                tag = " *NEW BEST*"
            print(f"[v2 val {step:05d}] finnish_val_loss={v_loss:.4f} (best={best_val:.4f}){tag}", flush=True)
            if step % save_every == 0 or step == max_steps:
                _save_ckpt(ckpt_dir / f"step_{step:06d}.pt", step, v_loss)
                vol.commit()
            model.train()

    _save_ckpt(run_dir / "final" / "model.pt", max_steps, best_val)
    vol.commit()
    return {
        "run_name": run_name,
        "max_steps": max_steps,
        "best_finnish_val_loss": round(best_val, 5),
        "elapsed_sec": round(time.time() - t0, 1),
    }


# ---------------------------------------------------------------------------
# Stage 4: Evaluate `v2` + Flow-Matching Expression on 4 Finnish Benchmarks
# ---------------------------------------------------------------------------


@app.function(image=svs_image, volumes={VOL_MOUNT: vol}, gpu="L4", cpu=4, memory=16384, timeout=900)
def eval_v2(
    run_name: str = "finnish_svs_v2",
    ckpt_rel: str = "runs/finnish_svs_v2/final/model.pt",
    expr_rel: str = "runs/finnish_svs_v2/expression/flow_expr_v2.pt",
    fi_cache_name: str = "fi_svs_v1",
    expression_mode: str = "flow",
    humanize: float = 0.55,
    expr_cfg: float = 1.5,
    guidance_scale: float = 2.0,
    steps: int = 20,
    tag: str = "v2_flow",
) -> dict[str, Any]:
    """Evaluate `v2` acoustic model + Flow-Matching F0 expression on the 4 fixed Finnish singing benchmarks."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio
    from torchfcpe import spawn_bundled_infer_model
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline as hf_pipeline

    from engine.svs_flow_expression import FlowF0Config, FlowF0ExpressionPredictor
    from engine.svs_model import FinnishSVSConfig, FinnishSVSModel
    from engine.svs_planner import SVS_HOP_SEC, SVS_SAMPLE_RATE, f0_hz_to_log2_norm, plan_phrase_frames
    from engine.training.distill import compute_finnish_cer_nospace, measure_fcpe_note_fidelity
    from engine.training.gtsinger_prep import build_score_frame_features

    vol.reload()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

    ck = torch.load(Path(VOL_MOUNT) / ckpt_rel, map_location="cpu", weights_only=False)
    cfg = FinnishSVSConfig.from_dict(ck["config"])
    model = FinnishSVSModel(cfg).to(device).eval()
    model.load_state_dict(ck["state_dict"], strict=True)

    flow_f0 = None
    if expression_mode == "flow":
        eck = torch.load(Path(VOL_MOUNT) / expr_rel, map_location="cpu", weights_only=False)
        flow_f0 = FlowF0ExpressionPredictor(FlowF0Config.from_dict(eck["f0_config"])).to(device).eval()
        flow_f0.load_state_dict(eck["f0_state_dict"], strict=True)

    # Load persona reference mels + 1 heldout Finnish singing clip
    cache_root = Path(VOL_MOUNT) / "svs_cache" / fi_cache_name
    c_manifest = json.loads((cache_root / "cache_manifest.json").read_text(encoding="utf-8"))
    ref_by_persona: dict[str, torch.Tensor] = {}
    gt_val_sing: dict[str, Any] | None = None
    for s_name in c_manifest["shards"]:
        for it in torch.load(cache_root / s_name, map_location="cpu", weights_only=False):
            if int(it["mode_id"]) == 1:
                spk = str(it["speaker_id"])
                if it["split"] == "train" and spk not in ref_by_persona and int(it["n_frames"]) >= 250:
                    ref_by_persona[spk] = it["mel"][:300].float()
                elif it["split"] == "val" and gt_val_sing is None and 300 <= int(it["n_frames"]) <= 750:
                    gt_val_sing = it

    vocoder = _load_bigvgan(device)
    fcpe = spawn_bundled_infer_model(device=str(device))
    whisper_id = "openai/whisper-large-v3-turbo"
    w_proc = AutoProcessor.from_pretrained(whisper_id)
    w_model = AutoModelForSpeechSeq2Seq.from_pretrained(whisper_id, torch_dtype=torch.float16).to(device).eval()
    asr = hf_pipeline(
        "automatic-speech-recognition",
        model=w_model,
        tokenizer=w_proc.tokenizer,
        feature_extractor=w_proc.feature_extractor,
        torch_dtype=torch.float16,
        device=0,
    )

    benchmarks = [
        (
            "katkarapu_soprano",
            "fi_soprano_bright",
            "katkarapu ui hiljaa yössä tänään",
            [
                {"pitch": 67, "start_beat": 0.0, "dur_beats": 0.75},
                {"pitch": 69, "start_beat": 0.75, "dur_beats": 0.75},
                {"pitch": 71, "start_beat": 1.5, "dur_beats": 0.75},
                {"pitch": 72, "start_beat": 2.25, "dur_beats": 1.25},
                {"pitch": 74, "start_beat": 3.5, "dur_beats": 1.25},
                {"pitch": 72, "start_beat": 4.75, "dur_beats": 1.0},
                {"pitch": 71, "start_beat": 5.75, "dur_beats": 1.25},
                {"pitch": 69, "start_beat": 7.0, "dur_beats": 1.25},
                {"pitch": 67, "start_beat": 8.25, "dur_beats": 1.25},
                {"pitch": 69, "start_beat": 9.5, "dur_beats": 1.0},
                {"pitch": 67, "start_beat": 10.5, "dur_beats": 2.0},
            ],
            116.0,
        ),
        (
            "kaunis_yo_alto",
            "fi_alto_pop",
            "kaunis yö loistaa yli järven",
            [
                {"pitch": 60, "start_beat": 0.0, "dur_beats": 1.0},
                {"pitch": 62, "start_beat": 1.0, "dur_beats": 1.0},
                {"pitch": 64, "start_beat": 2.0, "dur_beats": 2.0},
                {"pitch": 65, "start_beat": 4.0, "dur_beats": 1.0},
                {"pitch": 64, "start_beat": 5.0, "dur_beats": 1.5},
                {"pitch": 62, "start_beat": 6.5, "dur_beats": 1.0},
                {"pitch": 60, "start_beat": 7.5, "dur_beats": 1.0},
                {"pitch": 62, "start_beat": 8.5, "dur_beats": 1.0},
                {"pitch": 60, "start_beat": 9.5, "dur_beats": 2.0},
            ],
            108.0,
        ),
        (
            "musta_joulu",
            "fi_baritone_ballad",
            "musta joulu saapuu kylmään maahan",
            [
                {"pitch": 53, "start_beat": 0.0, "dur_beats": 1.0},
                {"pitch": 55, "start_beat": 1.0, "dur_beats": 1.0},
                {"pitch": 57, "start_beat": 2.0, "dur_beats": 1.5},
                {"pitch": 55, "start_beat": 3.5, "dur_beats": 1.0},
                {"pitch": 53, "start_beat": 4.5, "dur_beats": 1.5},
                {"pitch": 52, "start_beat": 6.0, "dur_beats": 1.0},
                {"pitch": 50, "start_beat": 7.0, "dur_beats": 1.25},
                {"pitch": 52, "start_beat": 8.25, "dur_beats": 1.25},
                {"pitch": 53, "start_beat": 9.5, "dur_beats": 1.25},
                {"pitch": 50, "start_beat": 10.75, "dur_beats": 2.25},
            ],
            96.0,
        ),
    ]

    out_dir = Path(VOL_MOUNT) / "runs" / run_name / f"eval_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    report: list[dict[str, Any]] = []

    for b_idx, (name, persona, lyric, notes, bpm) in enumerate(benchmarks):
        sec_per_beat = 60.0 / bpm
        dur_sec = max((n["start_beat"] + n["dur_beats"]) * sec_per_beat for n in notes) + 0.35
        feats = plan_phrase_frames(
            notes,
            lyric,
            dur_sec,
            bpm=bpm,
            vibrato_depth_cents=0.0 if expression_mode == "flow" else 18.0,
            humanize=0.0 if expression_mode == "flow" else humanize,
        )
        ph_t = torch.from_numpy(feats.ph_ids).unsqueeze(0).to(device)
        rel_t = torch.from_numpy(feats.ph_rel_pos).unsqueeze(0).to(device)
        ldur_t = torch.from_numpy(feats.ph_log_dur).unsqueeze(0).to(device)
        f0_hz_use = feats.f0_hz.copy()
        uv_use = feats.uv_mask.copy()

        if flow_f0 is not None:
            sc_np, shz_np = build_score_frame_features(notes, feats.n_frames, hop_sec=SVS_HOP_SEC, bpm=bpm)
            sc_t = torch.from_numpy(sc_np).unsqueeze(0).to(device)
            with torch.amp.autocast("cuda", dtype=dtype):
                res_st, uv_prob = flow_f0.sample_expression(
                    ph_ids=ph_t,
                    score_cond=sc_t,
                    steps=16,
                    cfg_scale=expr_cfg,
                    seed=100 + b_idx,
                )
            res_np = res_st[0].detach().cpu().numpy()
            # Apply scaled Flow-Matching F0 residual on voiced frames!
            voiced = uv_use > 0.5
            f0_hz_use = np.where(voiced, f0_hz_use * (2.0 ** (humanize * res_np / 12.0)), 0.0).astype(np.float32)

        log2_f0_np, uv_np = f0_hz_to_log2_norm(f0_hz_use)
        f0_t = torch.from_numpy(log2_f0_np).unsqueeze(0).to(device)
        uv_t = torch.from_numpy(uv_np).unsqueeze(0).to(device)
        en_t = torch.from_numpy(feats.energy).unsqueeze(0).to(device)
        ref = ref_by_persona[persona] if persona in ref_by_persona else next(iter(ref_by_persona.values()))
        ref_t = ref.unsqueeze(0).to(device)
        ref_m = torch.ones((1, ref.shape[0]), device=device)

        with torch.inference_mode():
            with torch.amp.autocast("cuda", dtype=dtype):
                mel = model.sample_mel(
                    ph_ids=ph_t,
                    ph_rel_pos=rel_t,
                    ph_log_dur=ldur_t,
                    log2_f0_norm=f0_t,
                    uv_mask=uv_t,
                    energy=None,
                    mode_id=torch.ones((1,), dtype=torch.long, device=device),
                    ref_mel=ref_t,
                    ref_mask=ref_m,
                    steps=steps,
                    guidance_scale=guidance_scale,
                    solver="midpoint",
                    seed=200 + b_idx,
                )
            wav = vocoder(mel.float().transpose(1, 2)).squeeze().detach().cpu().numpy()

        wav_p = out_dir / f"{name}.flac"
        sf.write(str(wav_p), wav, SVS_SAMPLE_RATE, format="FLAC")

        wav_16k = torchaudio.functional.resample(
            torch.from_numpy(wav).unsqueeze(0).to(device), SVS_SAMPLE_RATE, 16000
        ).clamp(-1.0, 1.0)
        with torch.inference_mode():
            f0_pred = fcpe.infer(wav_16k.unsqueeze(-1), sr=16000, decoder_mode="local_argmax", threshold=0.006)
        f0_pred_np = f0_pred.squeeze().detach().cpu().numpy()
        sec_per_beat = 60.0 / bpm
        note_evs = [
            {"pitch": n["pitch"], "start_sec": n["start_beat"] * sec_per_beat, "end_sec": (n["start_beat"] + n["dur_beats"]) * sec_per_beat}
            for n in notes
        ]
        pitch_m = measure_fcpe_note_fidelity(note_evs, f0_pred_np.tolist(), hop_sec=0.010)
        asr_out = asr(
            {"array": wav_16k[0].detach().cpu().numpy(), "sampling_rate": 16000},
            generate_kwargs={"language": "finnish", "task": "transcribe", "max_new_tokens": 96},
        )
        hyp = str(asr_out.get("text", "")).strip()
        cer = compute_finnish_cer_nospace(lyric, hyp)
        rec = {
            "name": name,
            "ref_lyric": lyric,
            "whisper_hyp": hyp,
            "cer_nospace": round(float(cer), 4),
            "exact_pitch": round(float(pitch_m["fcpe_within_1st"]), 4),
            "oct_fold": round(float(pitch_m["fcpe_oct_fold"]), 4),
            "med_cents": round(float(pitch_m["fcpe_median_cents_err"]), 1),
        }
        report.append(rec)
        print(f"[eval_v2 {name}] CER={rec['cer_nospace']*100:.2f}% pitch={rec['exact_pitch']*100:.2f}% hyp={hyp!r}", flush=True)

    mean_cer = float(np.mean([r["cer_nospace"] for r in report]))
    mean_pitch = float(np.mean([r["exact_pitch"] for r in report]))
    summary = {
        "tag": tag,
        "ckpt_rel": ckpt_rel,
        "expression_mode": expression_mode,
        "mean_cer_nospace": round(mean_cer, 4),
        "mean_exact_pitch": round(mean_pitch, 4),
        "benchmarks": report,
    }
    (out_dir / "eval_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    vol.commit()
    print(f"[eval_v2] SUMMARY ({tag}): mean_cer={mean_cer*100:.2f}%, mean_exact_pitch={mean_pitch*100:.2f}%", flush=True)
    return summary


@app.local_entrypoint()
def main(
    stage: str = "preprocess_gtsinger",
    limit: int = 0,
    max_steps: int = 12000,
    f0_steps: int = 15000,
    dur_steps: int = 5000,
    ckpt_rel: str = "runs/finnish_svs_v2/final/model.pt",
    expression_mode: str = "flow",
    tag: str = "v2_flow",
    force: bool = False,
) -> None:
    if stage == "preprocess_gtsinger":
        res = preprocess_gtsinger.remote(limit=limit, force=force)
    elif stage == "train_flow_expr":
        res = train_flow_expression.remote(f0_steps=f0_steps, dur_steps=dur_steps)
    elif stage == "train_svs_v2":
        res = train_svs_v2.remote(max_steps=max_steps)
    elif stage == "eval_v2":
        res = eval_v2.remote(ckpt_rel=ckpt_rel, expression_mode=expression_mode, tag=tag)
    else:
        raise ValueError(f"Unknown stage: {stage!r}")
    print(json.dumps(res, indent=2, ensure_ascii=False))
