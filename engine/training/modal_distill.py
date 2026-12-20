#!/usr/bin/env python3
"""Standalone Modal.com Stage 5 XL Finnish Singing Distillation + Alignment pipeline (`WRK-005b`).

Generates clean, pitch-verified, Whisper-verified, IPA+F0-aligned 48 kHz Finnish singing clips on
`daw-instrument-vol:/vol/aligned/finnish_distill_stage5` using:
  - ACE-Step 1.5 XL Base + Stage 5 Dual-LoRA (`/vol/runs/stage5_fi_vocal_xl/best/adapter`)
  - Deterministic 1:1 syllable-to-note melodies (`engine/training/distill.py`, enforcing T01 & T04)
  - `openai/whisper-large-v3-turbo` Finnish CER verification
  - `MMS_FA` forced alignment (`engine/training/alignment.py`) + 100 Hz `torchfcpe` F0 + RMS

Outputs use the exact same `manifest.jsonl` + `vocab.json` + sharded `.npz` schema as
`/vol/aligned/finnish_vocal_hq`, ready for unified loading in `WRK-006` SVS training.

Usage:
  1. Fast 8-clip smoke test (~1 min on 1x L40S, ~$0.05):
       modal run engine/training/modal_distill.py --count 8
  2. Full distillation run (~900 candidates across up to 6x L40S, ~15-20 min wall-clock, ~$2.50-$3.50):
       modal run engine/training/modal_distill.py --count 900 --shard-size 50
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "super-studio-finnish-distill"
VOLUME_NAME = "daw-instrument-vol"
VOL_MOUNT = "/vol"
ACESTEP_ROOT = "/opt/ACE-Step-1.5"
F0_HOP_SEC = 0.010

app = modal.App(APP_NAME)
vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

distill_image = (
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
        "torchfcpe",
        "tqdm",
    )
    .run_commands(
        f"git clone --depth 1 https://github.com/ace-step/ACE-Step-1.5.git {ACESTEP_ROOT}",
        f"pip install --no-deps -e {ACESTEP_ROOT}",
    )
    .env(
        {
            "PYTHONPATH": f"/app:{ACESTEP_ROOT}",
            "HF_HOME": f"{VOL_MOUNT}/hf_cache",
            "TORCH_HOME": f"{VOL_MOUNT}/torch_cache",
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


def _link_checkpoints() -> None:
    ckpt_link = Path(ACESTEP_ROOT) / "checkpoints"
    if ckpt_link.exists() or ckpt_link.is_symlink():
        if ckpt_link.is_symlink():
            ckpt_link.unlink()
        else:
            shutil.rmtree(ckpt_link)
    ckpt_link.symlink_to(Path(VOL_MOUNT) / "checkpoints")


def _compute_frame_rms(mono_f32: Any, sr: int, n_frames: int, hop_sec: float = F0_HOP_SEC) -> Any:
    import numpy as np

    hop = max(1, int(round(hop_sec * sr)))
    win = max(hop * 2, int(round(0.025 * sr)))
    half = win // 2
    padded = np.pad(mono_f32.astype(np.float32), (half, half), mode="reflect")
    rms = np.zeros(n_frames, dtype=np.float32)
    n_pad = len(padded)
    for i in range(n_frames):
        c = max(0, min(n_pad - win, i * hop))
        seg = padded[c : c + win]
        rms[i] = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2))) if len(seg) > 0 else 0.0
    return rms


@app.function(image=cpu_image, volumes={VOL_MOUNT: vol}, cpu=2, memory=4096, timeout=600)
def plan_distill_jobs(count: int = 900, seed: int = 505) -> list[dict[str, Any]]:
    """Build deterministic 1:1 Finnish singing distillation jobs from aligned Finnish HQ sentences."""
    from engine.training.distill import build_distill_job_specs

    aligned_p = Path(VOL_MOUNT) / "aligned" / "finnish_vocal_hq" / "manifest.jsonl"
    raw_p = Path(VOL_MOUNT) / "finnish_vocal_hq" / "manifest.jsonl"
    src_p = aligned_p if aligned_p.is_file() else raw_p
    if not src_p.is_file():
        raise RuntimeError(f"Missing Finnish manifest at {aligned_p} or {raw_p}")

    records = [json.loads(ln) for ln in src_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    jobs = build_distill_job_specs(records, count=count, seed=seed)
    return [j.to_dict() for j in jobs]


@app.cls(
    image=distill_image,
    volumes={VOL_MOUNT: vol},
    gpu="L40S",
    cpu=4,
    memory=32768,
    timeout=3600,
    max_containers=6,
)
class Stage5Distiller:
    """Warm L40S container holding ACE-Step 4B XL + Stage 5 Dual-LoRA + Whisper-v3-turbo + MMS_FA + FCPE."""

    @modal.enter()
    def setup(self) -> None:
        import torch
        from acestep.handler import AceStepHandler
        from torchaudio.pipelines import MMS_FA as mms_bundle
        from torchfcpe import spawn_bundled_infer_model
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline as hf_pipeline

        from engine.lora_utils import load_super_lora

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        _link_checkpoints()

        # 1. ACE-Step 1.5 XL Base + Stage 5 Dual-LoRA
        dit = AceStepHandler()
        msg, ok = dit.initialize_service(
            project_root=ACESTEP_ROOT,
            config_path="acestep-v15-xl-base",
            device="cuda",
            use_flash_attention=False,
            compile_model=False,
        )
        if not ok:
            raise RuntimeError(f"ACE-Step init failed: {msg}")
        lora_dir = Path(VOL_MOUNT) / "runs" / "stage5_fi_vocal_xl" / "best" / "adapter"
        if not lora_dir.is_dir():
            raise RuntimeError(f"Missing Stage 5 Dual-LoRA at {lora_dir}")
        info = load_super_lora(dit, lora_dir, decoder_scale=1.0, lyric_scale=1.0)
        self.dit = dit
        print(f"[Stage5Distiller] Loaded ACE-Step XL + Dual-LoRA: {info}", flush=True)

        # 2. Whisper-large-v3-turbo on GPU for accurate Finnish singing CER
        w_id = "openai/whisper-large-v3-turbo"
        w_dtype = torch.float16
        w_model = AutoModelForSpeechSeq2Seq.from_pretrained(w_id, torch_dtype=w_dtype, low_cpu_mem_usage=True).to(self.device)
        w_proc = AutoProcessor.from_pretrained(w_id)
        self.whisper = hf_pipeline(
            "automatic-speech-recognition",
            model=w_model,
            tokenizer=w_proc.tokenizer,
            feature_extractor=w_proc.feature_extractor,
            torch_dtype=w_dtype,
            device=0,
        )

        # 3. MMS_FA + torchfcpe for immediate SVS-ready alignment + 100 Hz F0
        self.mms_sr = int(mms_bundle.sample_rate)
        self.mms_model = mms_bundle.get_model(with_star=False).to(self.device).eval()
        self.mms_tokenizer = mms_bundle.get_tokenizer()
        self.mms_aligner = mms_bundle.get_aligner()
        self.mms_labels = mms_bundle.get_labels(star=None)
        self.fcpe_model = spawn_bundled_infer_model(device=str(self.device))
        print(f"[Stage5Distiller] Ready on {self.device} (ACE-Step + Whisper-v3-turbo + MMS_FA + FCPE)", flush=True)

    @modal.method()
    def distill_shard(
        self,
        shard_idx: int,
        jobs: list[dict[str, Any]],
        out_dir_str: str,
        steps: int = 32,
        cfg: float = 2.6,
        force: bool = False,
    ) -> dict[str, Any]:
        import numpy as np
        import soundfile as sf
        import torch
        import torchaudio
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        from engine import SUPER_INSTRUMENT_INSTRUCTION, compute_finnish_cer, measure_pitch_fidelity
        from engine.audio_io import read_audio_file, write_audio_file
        from engine.guide_synth import GuideNote, render_notes_to_guide
        from engine.training.alignment import (
            CharSpan,
            build_mms_subword_transcript,
            evaluate_alignment_quality,
            prepare_alignment_words,
            project_char_spans_to_ipa,
        )
        from engine.training.distill import (
            classify_distill_tier,
            compute_finnish_cer_nospace,
            measure_fcpe_note_fidelity,
        )

        t0 = time.time()
        out_root = Path(out_dir_str)
        audio_dir = out_root / "audio"
        shard_jsonl = out_root / "shards" / f"shard_{shard_idx:03d}.jsonl"
        f0_npz = out_root / "f0_shards" / f"f0_shard_{shard_idx:03d}.npz"
        audio_dir.mkdir(parents=True, exist_ok=True)
        shard_jsonl.parent.mkdir(parents=True, exist_ok=True)
        f0_npz.parent.mkdir(parents=True, exist_ok=True)

        if shard_jsonl.is_file() and f0_npz.is_file() and not force:
            n_existing = sum(1 for ln in shard_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip())
            if n_existing == len(jobs):
                print(f"[distill shard {shard_idx:03d}] Already complete ({n_existing} jobs), skipping.", flush=True)
                return {"shard_idx": shard_idx, "count": n_existing, "skipped": True}

        out_records: list[dict[str, Any]] = []
        npz_arrays: dict[str, Any] = {}
        tier_counts = {"strict_gold": 0, "gold": 0, "silver": 0, "reject": 0}

        with tempfile.TemporaryDirectory(prefix=f"distill_s{shard_idx:03d}_") as tmp_s:
            tmp_dir = Path(tmp_s)

            for job in jobs:
                job_id = str(job["job_id"])
                dur_sec = float(job["duration_sec"])
                plain_text = str(job["plain_text"])
                lyrics = str(job["lyrics"])

                entry: dict[str, Any] = {
                    "id": job_id,
                    "wav_path": "",
                    "text": plain_text,
                    "lyrics": lyrics,
                    "source": "stage5_distill",
                    "speaker_id": str(job["persona_id"]),
                    "gender": str(job["gender"]),
                    "sample_rate": 48000,
                    "duration_sec": dur_sec,
                    "aligner": "mms_fa",
                    "f0_extractor": "torchfcpe",
                    "f0_hop_sec": F0_HOP_SEC,
                    "f0_shard": f"f0_shards/f0_shard_{shard_idx:03d}.npz",
                    "distill": {
                        "source_clip_id": job["source_clip_id"],
                        "persona_id": job["persona_id"],
                        "caption": job["caption"],
                        "bpm": int(job["bpm"]),
                        "keyscale": str(job["keyscale"]),
                        "scale_name": str(job["scale_name"]),
                        "syllable_count": int(job["syllable_count"]),
                        "seed": int(job["seed"]),
                        "notes": job["notes"],
                    },
                }

                try:
                    # 1. Render 48 kHz neutral guide audio from exact 1:1 syllable-aligned notes
                    g_notes = [
                        GuideNote(float(n["start_sec"]), float(n["end_sec"]), int(n["pitch"]), float(n["velocity"]))
                        for n in job["notes"]
                    ]
                    guide_arr = render_notes_to_guide(g_notes, dur_sec, sample_rate=48000, attack_ms=8.0, release_ms=14.0)
                    guide_p = tmp_dir / f"{job_id}_guide.wav"
                    write_audio_file(guide_p, guide_arr, 48000)

                    # 2. Generate 48 kHz Finnish singing via Stage 5 XL Dual-LoRA
                    params = GenerationParams(
                        task_type="lego",
                        instruction=SUPER_INSTRUMENT_INSTRUCTION,
                        src_audio=str(guide_p),
                        reference_audio=None,
                        repainting_start=0.0,
                        repainting_end=dur_sec,
                        caption=str(job["caption"]),
                        lyrics=lyrics,
                        instrumental=False,
                        vocal_language="fi",
                        duration=dur_sec,
                        bpm=int(job["bpm"]),
                        keyscale=str(job["keyscale"]),
                        inference_steps=int(steps),
                        guidance_scale=float(cfg),
                        use_adg=True,
                        shift=3.0,
                        seed=int(job["seed"]),
                        thinking=False,
                    )
                    res = generate_music(
                        self.dit,
                        llm_handler=None,
                        params=params,
                        config=GenerationConfig(
                            batch_size=1,
                            use_random_seed=False,
                            seeds=[int(job["seed"])],
                            audio_format="wav",
                        ),
                        save_dir=str(tmp_dir / "gen"),
                    )
                    if not res.success or not res.audios:
                        raise RuntimeError(f"generate_music failed: {getattr(res, 'error', 'unknown')}")

                    gen_path = Path(res.audios[0]["path"])
                    gen_arr, sr = read_audio_file(gen_path, target_sr=48000)
                    # Trim to exact guide duration
                    target_n = min(len(gen_arr), len(guide_arr))
                    gen_arr = gen_arr[:target_n]
                    guide_trim = guide_arr[:target_n]
                    actual_dur = float(len(gen_arr)) / 48000.0
                    mono_48k = gen_arr.mean(axis=1).astype(np.float32)

                    # Resample to 16 kHz once for Whisper + MMS_FA + FCPE
                    wav_t = torch.from_numpy(mono_48k).unsqueeze(0)
                    wav_16k = torchaudio.functional.resample(wav_t, orig_freq=48000, new_freq=self.mms_sr).clamp(-1.0, 1.0)
                    wav_16k_np = wav_16k.squeeze(0).numpy().astype(np.float32)
                    wav_16k_dev = wav_16k.to(self.device)

                    # 3. Whisper-large-v3-turbo Finnish CER (cap max_new_tokens to prevent singing decode loops)
                    w_out = self.whisper(
                        {"array": wav_16k_np, "sampling_rate": self.mms_sr},
                        generate_kwargs={"language": "finnish", "task": "transcribe", "max_new_tokens": 160},
                    )
                    hyp = str(w_out.get("text", "")).strip()
                    cer_rep = compute_finnish_cer(lyrics, hyp)
                    cer_raw = float(cer_rep["cer"])
                    cer_nospace = compute_finnish_cer_nospace(lyrics, hyp)
                    cer = min(cer_raw, cer_nospace)

                    # 4. 100 Hz F0 via torchfcpe + RMS + pitch fidelity
                    n_f0_frames = max(1, int(round(actual_dur / F0_HOP_SEC)))
                    with torch.inference_mode():
                        f0_t = self.fcpe_model.infer(
                            wav_16k_dev.unsqueeze(-1),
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
                        xp = np.linspace(0.0, 1.0, len(f0_hz))
                        f0_hz = np.interp(np.linspace(0.0, 1.0, n_f0_frames), xp, f0_hz).astype(np.float32)
                    f0_hz = np.where(np.isfinite(f0_hz) & (f0_hz >= 45.0), f0_hz, 0.0).astype(np.float32)
                    rms = _compute_frame_rms(mono_48k, 48000, n_f0_frames, hop_sec=F0_HOP_SEC)

                    fcpe_pf = measure_fcpe_note_fidelity(job["notes"], f0_hz.tolist(), hop_sec=F0_HOP_SEC)
                    guide_pf = measure_pitch_fidelity(guide_trim, gen_arr, 48000, fmin=65.0)
                    best_oct_fold = max(float(fcpe_pf["fcpe_oct_fold"]), float(guide_pf["within_1_semitone_octave_folded"]))

                    # 5. Forced alignment via MMS_FA -> canonical Finnish IPA
                    words = prepare_alignment_words(plain_text)
                    mms_subwords = build_mms_subword_transcript(words)
                    tokens = self.mms_tokenizer(mms_subwords)
                    with torch.inference_mode():
                        emissions, _ = self.mms_model(wav_16k_dev)
                        emissions = torch.log_softmax(emissions, dim=-1)
                    emission_0 = emissions[0].detach().cpu()
                    token_spans_by_sw = self.mms_aligner(emission_0, tokens)
                    sec_per_frame = actual_dur / float(max(1, int(emission_0.shape[0])))

                    char_spans: list[CharSpan] = []
                    for sw_str, sw_spans in zip(mms_subwords, token_spans_by_sw):
                        if len(sw_spans) != len(sw_str):
                            raise ValueError(f"MMS_FA span mismatch for {sw_str!r}")
                        for sp in sw_spans:
                            char_spans.append(
                                CharSpan(
                                    char=str(self.mms_labels[int(sp.token)]),
                                    start_sec=float(sp.start) * sec_per_frame,
                                    end_sec=float(sp.end) * sec_per_frame,
                                    score=float(sp.score),
                                )
                            )

                    phonemes, word_spans, raw_stats = project_char_spans_to_ipa(
                        words,
                        char_spans,
                        actual_dur,
                        max_intra_word_gap_sec=0.45,  # singing holds vowels longer than speech!
                        frame_sec=sec_per_frame,
                    )
                    align_q = evaluate_alignment_quality(
                        raw_stats=raw_stats,
                        word_spans=word_spans,
                        f0_hz=f0_hz.tolist(),
                        min_mean_score=0.22,
                    )

                    tier, tier_reasons = classify_distill_tier(
                        cer=cer,
                        oct_fold=best_oct_fold,
                        align_ok=align_q.ok,
                        voiced_ratio=align_q.voiced_ratio,
                        f0_range_semitones=float(fcpe_pf["f0_range_semitones"]),
                    )
                    tier_counts[tier] += 1

                    # Persist lossless 48 kHz FLAC + F0/RMS for all accepted tiers (strict_gold / gold / silver)
                    saved_audio_str = ""
                    if tier != "reject":
                        flac_dst = audio_dir / f"{job_id}.flac"
                        # Normalize peaks gently if above 0.98
                        pk = float(np.max(np.abs(gen_arr))) + 1e-9
                        save_arr = gen_arr * (0.95 / pk) if pk > 0.98 else gen_arr
                        sf.write(str(flac_dst), save_arr, 48000, subtype="PCM_24")
                        saved_audio_str = str(flac_dst)
                        npz_arrays[f"{job_id}__f0"] = f0_hz
                        npz_arrays[f"{job_id}__rms"] = rms

                    q_dict = align_q.to_dict()
                    q_dict["ok"] = tier != "reject"
                    q_dict["tier"] = tier
                    q_dict["cer"] = cer
                    q_dict["fcpe_oct_fold"] = float(fcpe_pf["fcpe_oct_fold"])
                    q_dict["fcpe_within_1st"] = float(fcpe_pf["fcpe_within_1st"])
                    q_dict["guide_oct_fold"] = float(guide_pf["within_1_semitone_octave_folded"])
                    q_dict["f0_range_semitones"] = float(fcpe_pf["f0_range_semitones"])
                    q_dict["reject_reasons"] = sorted(set(q_dict.get("reject_reasons", [])) | set(tier_reasons))

                    entry["wav_path"] = saved_audio_str
                    entry["duration_sec"] = round(actual_dur, 4)
                    entry["ipa_text"] = " ".join(w.ipa for w in words)
                    entry["n_f0_frames"] = n_f0_frames if tier != "reject" else 0
                    entry["phonemes"] = [p.to_dict() for p in phonemes]
                    entry["words"] = [w.to_dict() for w in word_spans]
                    entry["quality"] = q_dict
                    entry["distill"].update(
                        {
                            "tier": tier,
                            "cer": cer,
                            "cer_raw": cer_raw,
                            "cer_nospace": cer_nospace,
                            "whisper_fi": hyp,
                            **fcpe_pf,
                            "guide_oct_fold": float(guide_pf["within_1_semitone_octave_folded"]),
                            "guide_within_1st": float(guide_pf["within_1_semitone"]),
                        }
                    )

                    # Clean temp wavs immediately to keep /tmp tiny
                    gen_path.unlink(missing_ok=True)
                    guide_p.unlink(missing_ok=True)

                except Exception as exc:
                    tier_counts["reject"] += 1
                    entry.update(
                        {
                            "ipa_text": "",
                            "n_f0_frames": 0,
                            "phonemes": [],
                            "words": [],
                            "quality": {
                                "ok": False,
                                "tier": "reject",
                                "cer": 1.0,
                                "mean_score": 0.0,
                                "reject_reasons": [f"exception:{type(exc).__name__}"],
                                "error_detail": str(exc)[:300],
                            },
                        }
                    )

                out_records.append(entry)

        # Atomic shard commit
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
            f"[distill shard {shard_idx:03d}] Done {len(out_records)} jobs in {elapsed}s | tiers={tier_counts}",
            flush=True,
        )
        return {
            "shard_idx": shard_idx,
            "count": len(out_records),
            "tiers": tier_counts,
            "elapsed_sec": elapsed,
            "skipped": False,
        }


@app.function(image=cpu_image, volumes={VOL_MOUNT: vol}, cpu=2, memory=8192, timeout=1800)
def merge_distill_outputs(out_dir_str: str, num_shards: int) -> dict[str, Any]:
    """Merge per-shard distillation JSONLs into `manifest.jsonl`, `vocab.json`, and `summary.json`."""
    from engine.training.alignment import build_finnish_ipa_vocab, summarize_alignment_records

    vol.reload()
    out_root = Path(out_dir_str)
    all_records: list[dict[str, Any]] = []
    for s_idx in range(num_shards):
        sp = out_root / "shards" / f"shard_{s_idx:03d}.jsonl"
        if not sp.is_file():
            raise FileNotFoundError(f"Missing distillation shard: {sp}")
        for raw_line in sp.read_text(encoding="utf-8").splitlines():
            if raw_line.strip():
                all_records.append(json.loads(raw_line))

    manifest_p = out_root / "manifest.jsonl"
    tmp_m = manifest_p.with_suffix(".tmp.jsonl")
    with tmp_m.open("w", encoding="utf-8") as fh:
        for rec in all_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp_m.replace(manifest_p)

    (out_root / "vocab.json").write_text(
        json.dumps(build_finnish_ipa_vocab(), indent=2, ensure_ascii=False), encoding="utf-8"
    )

    summary = summarize_alignment_records(all_records)
    tiers: dict[str, int] = {"strict_gold": 0, "gold": 0, "silver": 0, "reject": 0}
    by_persona: dict[str, dict[str, int]] = {}
    ok_cers: list[float] = []
    ok_octs: list[float] = []
    samples: list[dict[str, Any]] = []

    for rec in all_records:
        q = rec.get("quality") or {}
        t = str(q.get("tier", "reject"))
        tiers[t] = tiers.get(t, 0) + 1
        pid = str(rec.get("speaker_id", "unknown"))
        pb = by_persona.setdefault(pid, {"total": 0, "accepted": 0, "strict_gold": 0, "gold": 0, "silver": 0})
        pb["total"] += 1
        if t != "reject":
            pb["accepted"] += 1
            pb[t] = pb.get(t, 0) + 1
            ok_cers.append(float(q.get("cer", 0.0)))
            ok_octs.append(float(q.get("fcpe_oct_fold", 0.0)))
            if len(samples) < 4:
                samples.append(
                    {
                        "id": rec["id"],
                        "tier": t,
                        "persona": pid,
                        "duration_sec": rec["duration_sec"],
                        "text": rec["text"],
                        "whisper_fi": (rec.get("distill") or {}).get("whisper_fi", ""),
                        "cer": q.get("cer"),
                        "fcpe_oct_fold": q.get("fcpe_oct_fold"),
                        "fcpe_within_1st": q.get("fcpe_within_1st"),
                        "mean_align_score": q.get("mean_score"),
                        "median_f0_hz": q.get("median_f0_hz"),
                    }
                )

    summary.update(
        {
            "output_dir": str(out_root),
            "num_shards": num_shards,
            "tiers": tiers,
            "accepted_total": tiers["strict_gold"] + tiers["gold"] + tiers["silver"],
            "mean_accepted_cer": round(sum(ok_cers) / float(max(1, len(ok_cers))), 4),
            "mean_accepted_fcpe_oct_fold": round(sum(ok_octs) / float(max(1, len(ok_octs))), 4),
            "by_persona": dict(sorted(by_persona.items())),
            "samples": samples,
        }
    )
    (out_root / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    vol.commit()
    return summary


@app.local_entrypoint()
def main(
    count: int = 900,
    shard_size: int = 50,
    steps: int = 32,
    cfg: float = 2.6,
    seed: int = 505,
    out_name: str = "",
    force: bool = False,
) -> None:
    """Run sharded Stage 5 XL Finnish singing distillation + alignment on Modal L40S GPUs."""
    t_start = time.time()
    jobs = plan_distill_jobs.remote(count=count, seed=seed)
    if not jobs:
        raise RuntimeError("Planned 0 distillation jobs")

    eff_out = out_name.strip() or (
        f"finnish_distill_smoke_{count}" if count <= 32 else "finnish_distill_stage5"
    )
    out_dir_str = f"{VOL_MOUNT}/aligned/{eff_out}"
    eff_shard = max(1, int(shard_size))
    chunks = [jobs[i : i + eff_shard] for i in range(0, len(jobs), eff_shard)]
    print(
        f"[modal_distill] Generating + aligning {len(jobs)} Finnish singing clips across "
        f"{len(chunks)} shard(s) -> {out_dir_str}",
        flush=True,
    )

    distiller = Stage5Distiller()
    shard_results = list(
        distiller.distill_shard.map(
            list(range(len(chunks))),
            chunks,
            [out_dir_str] * len(chunks),
            [steps] * len(chunks),
            [cfg] * len(chunks),
            [force] * len(chunks),
        )
    )
    summary = merge_distill_outputs.remote(out_dir_str=out_dir_str, num_shards=len(chunks))
    summary["wall_elapsed_sec"] = round(time.time() - t_start, 2)
    summary["shard_results"] = shard_results
    print(json.dumps(summary, indent=2, ensure_ascii=False))
