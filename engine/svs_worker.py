#!/usr/bin/env python3
"""Standalone local Finnish SVS 2.0 + BigVGAN-v2 inference worker (`engine/svs_worker.py`).

Supports:
  - `--serve`: keeps the ~78.9M `FinnishSVSModel` + pretrained `BigVGAN-v2` warm in VRAM
    across requests on Intel Arc XPU / CUDA / CPU (~0.7 GB VRAM, ~1-2 s/clip warm).
  - One-shot mode: reads one JSON job from stdin and writes one JSON response to stdout.
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

_STUDIO_ROOT = Path(__file__).resolve().parent.parent
if str(_STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(_STUDIO_ROOT))

_BIGVGAN_ROOT_CANDIDATES = (
    Path(os.environ["SUPER_STUDIO_BIGVGAN_ROOT"]).expanduser()
    if os.environ.get("SUPER_STUDIO_BIGVGAN_ROOT")
    else None,
    _STUDIO_ROOT / ".venvs" / "repos" / "BigVGAN",
    Path.home() / "BigVGAN",
    Path("/opt/BigVGAN"),
)


def _resolve_bigvgan_root() -> Path | None:
    for cand in _BIGVGAN_ROOT_CANDIDATES:
        if cand is not None and (cand / "bigvgan.py").is_file():
            return cand
    return None


def _pick_device(requested: str) -> str:
    import torch

    if requested != "auto":
        return requested
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch, "xpu") and torch.xpu.is_available():
        return "xpu"
    return "cpu"


class _WarmSVSWorker:
    """Maintains warm ~78.9M `FinnishSVSModel` + frozen `BigVGAN-v2` across render requests."""

    def __init__(self) -> None:
        self.model: Any = None
        self.vocoder: Any = None
        self.expr_model: Any = None
        self.expr_ckpt_path: str | None = None
        self.flow_f0_model: Any = None
        self.flow_dur_model: Any = None
        self.flow_ckpt_path: str | None = None
        self.svc_tools: dict[str, Any] | None = None
        self.checkpoint_path: str | None = None
        self.device: str | None = None
        self.mel_basis: Any = None
        self.hann_win: Any = None

    def _ensure_expr_model(self, expr_path: str) -> Any:
        import torch

        from engine.svs_expression import PitchExpressionConfig, SingingExpressionPredictor

        norm = str(Path(expr_path).resolve())
        if self.expr_model is not None and self.expr_ckpt_path == norm:
            return self.expr_model
        ck = torch.load(norm, map_location="cpu", weights_only=False)
        cfg = PitchExpressionConfig.from_dict(ck.get("config") or {})
        m = SingingExpressionPredictor(cfg)
        m.load_state_dict(ck["state_dict"], strict=True)
        self.expr_model = m.eval().to(self.device)
        self.expr_ckpt_path = norm
        return self.expr_model

    def _ensure_flow_expr_models(self, flow_path: str) -> tuple[Any, Any]:
        import torch

        from engine.svs_flow_expression import (
            FlowDurationConfig,
            FlowDurationPredictor,
            FlowF0Config,
            FlowF0ExpressionPredictor,
        )

        norm = str(Path(flow_path).resolve())
        if self.flow_f0_model is not None and self.flow_ckpt_path == norm:
            return self.flow_f0_model, self.flow_dur_model
        ck = torch.load(norm, map_location="cpu", weights_only=False)
        f0_m = FlowF0ExpressionPredictor(FlowF0Config.from_dict(ck.get("f0_config") or {}))
        f0_m.load_state_dict(ck["f0_state_dict"], strict=True)
        self.flow_f0_model = f0_m.eval().to(self.device)
        dur_m = None
        if ck.get("dur_state_dict"):
            dur_m = FlowDurationPredictor(FlowDurationConfig.from_dict(ck.get("dur_config") or {}))
            dur_m.load_state_dict(ck["dur_state_dict"], strict=True)
            dur_m = dur_m.eval().to(self.device)
        self.flow_dur_model = dur_m
        self.flow_ckpt_path = norm
        return self.flow_f0_model, self.flow_dur_model

    def _extract_svc_features(
        self,
        source_vocal_path: str,
        lyrics: str,
        pitch_shift_semitones: float,
    ) -> tuple[Any, float]:
        import numpy as np
        import soundfile as sf
        import torch
        import torchaudio
        from torchaudio.pipelines import MMS_FA as mms_bundle
        from torchfcpe import spawn_bundled_infer_model

        from engine.svs_planner import rasterize_aligned_clip
        from engine.training.alignment import (
            CharSpan,
            build_mms_subword_transcript,
            prepare_alignment_words,
            project_char_spans_to_ipa,
        )

        if self.svc_tools is None:
            self.svc_tools = {
                "mms_sr": int(mms_bundle.sample_rate),
                "mms_model": mms_bundle.get_model(with_star=False).to(self.device).eval(),
                "mms_tokenizer": mms_bundle.get_tokenizer(),
                "mms_aligner": mms_bundle.get_aligner(),
                "mms_labels": mms_bundle.get_labels(star=None),
                "fcpe": spawn_bundled_infer_model(device=str(self.device)),
            }

        arr, sr = sf.read(str(source_vocal_path), dtype="float32", always_2d=False)
        mono = (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32)
        dur_sec = float(len(mono)) / float(max(1, sr))
        wav_t = torch.from_numpy(mono).unsqueeze(0)
        mms_sr = self.svc_tools["mms_sr"]
        wav_16k = (
            torchaudio.functional.resample(wav_t, orig_freq=sr, new_freq=mms_sr).clamp(-1.0, 1.0)
            if sr != mms_sr
            else wav_t.clamp(-1.0, 1.0)
        ).to(self.device)

        words = prepare_alignment_words(lyrics)
        if not words:
            raise ValueError("SVC mode requires non-empty Finnish lyrics matching the source vocal recording")
        mms_sw = build_mms_subword_transcript(words)
        tokens = self.svc_tools["mms_tokenizer"](mms_sw)
        with torch.inference_mode():
            em, _ = self.svc_tools["mms_model"](wav_16k)
            em = torch.log_softmax(em, dim=-1)[0].detach().cpu()
        sp_by_sw = self.svc_tools["mms_aligner"](em, tokens)
        sec_per_frame = dur_sec / float(max(1, int(em.shape[0])))
        char_spans = [
            CharSpan(
                char=str(self.svc_tools["mms_labels"][int(sp.token)]),
                start_sec=float(sp.start) * sec_per_frame,
                end_sec=float(sp.end) * sec_per_frame,
                score=float(sp.score),
            )
            for sw_s, sw_sp in zip(mms_sw, sp_by_sw)
            for sp in sw_sp
        ]
        phonemes, _, _ = project_char_spans_to_ipa(
            words, char_spans, dur_sec, max_intra_word_gap_sec=0.45, frame_sec=sec_per_frame
        )

        n_f0 = max(1, int(round(dur_sec / 0.010)))
        with torch.inference_mode():
            f0_t = self.svc_tools["fcpe"].infer(
                wav_16k.unsqueeze(-1),
                sr=mms_sr,
                decoder_mode="local_argmax",
                threshold=0.006,
                f0_min=50.0,
                f0_max=1100.0,
                interp_uv=False,
                output_interp_target_length=n_f0,
            )
        f0_hz = f0_t.reshape(-1).detach().cpu().numpy().astype(np.float32)
        f0_hz = np.where(np.isfinite(f0_hz) & (f0_hz >= 45.0), f0_hz, 0.0).astype(np.float32)
        if abs(float(pitch_shift_semitones)) > 1e-4:
            factor = float(2.0 ** (float(pitch_shift_semitones) / 12.0))
            f0_hz = np.where(f0_hz > 0.0, np.clip(f0_hz * factor, 50.0, 1100.0), 0.0).astype(np.float32)

        plan = rasterize_aligned_clip([p.to_dict() for p in phonemes], dur_sec, f0_hz=f0_hz, f0_hop_sec=0.010)
        return plan, dur_sec

    def ensure_loaded(self, checkpoint_path: str, device: str) -> tuple[bool, float]:
        import torch

        from engine.svs_model import FinnishSVSConfig, FinnishSVSModel, build_slaney_mel_basis
        from engine.svs_planner import SVS_VOCODER_REPO, SVS_WIN_SIZE

        t0 = time.perf_counter()
        eff_dev = _pick_device(device)
        norm_ckpt = str(Path(checkpoint_path).resolve())

        warm_hit = (
            self.model is not None
            and self.vocoder is not None
            and self.checkpoint_path == norm_ckpt
            and self.device == eff_dev
        )
        if warm_hit:
            return True, round(time.perf_counter() - t0, 3)

        if self.model is not None:
            del self.model
            self.model = None
            gc.collect()

        ck = torch.load(norm_ckpt, map_location="cpu", weights_only=False)
        cfg_dict = ck.get("config") or {}
        cfg = FinnishSVSConfig.from_dict(cfg_dict)
        model = FinnishSVSModel(cfg)
        state = ck.get("state_dict") or ck.get("ema_model") or ck.get("model")
        if state is None:
            raise RuntimeError(f"Checkpoint {norm_ckpt!r} missing `state_dict`/`ema_model`/`model`")
        model.load_state_dict(state, strict=True)
        model = model.eval().to(eff_dev)

        if self.vocoder is None or self.device != eff_dev:
            bg_root = _resolve_bigvgan_root()
            if bg_root is not None and str(bg_root) not in sys.path:
                sys.path.insert(0, str(bg_root))
            # NVIDIA BigVGAN's `utils.py` / `meldataset.py` import matplotlib & librosa solely for
            # training-time plotting/loading; shim them cleanly if absent in lightweight inference venvs.
            import types

            for _opt_mod in ("matplotlib", "matplotlib.pylab", "librosa", "librosa.filters"):
                if _opt_mod not in sys.modules:
                    try:
                        __import__(_opt_mod)
                    except ImportError:
                        stub = types.ModuleType(_opt_mod)
                        if _opt_mod == "matplotlib":
                            stub.use = lambda *a, **k: None  # type: ignore[attr-defined]
                        elif _opt_mod == "librosa.filters":
                            stub.mel = None  # type: ignore[attr-defined]
                        sys.modules[_opt_mod] = stub
            try:
                import bigvgan  # type: ignore
            except ImportError as exc:
                raise RuntimeError(
                    "Could not import NVIDIA `bigvgan`. Clone https://github.com/NVIDIA/BigVGAN into "
                    "`~/BigVGAN` or `.venvs/repos/BigVGAN` (or set $SUPER_STUDIO_BIGVGAN_ROOT)."
                ) from exc
            try:
                voc = bigvgan.BigVGAN.from_pretrained(SVS_VOCODER_REPO, use_cuda_kernel=False, local_files_only=True)
            except Exception:
                voc = bigvgan.BigVGAN.from_pretrained(SVS_VOCODER_REPO, use_cuda_kernel=False)
            voc.remove_weight_norm()
            self.vocoder = voc.eval().to(eff_dev)
            self.mel_basis = build_slaney_mel_basis().to(eff_dev)
            self.hann_win = torch.hann_window(SVS_WIN_SIZE, device=eff_dev, dtype=torch.float32)

        self.model = model
        self.checkpoint_path = norm_ckpt
        self.device = eff_dev
        return False, round(time.perf_counter() - t0, 3)

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        t_total0 = time.perf_counter()
        out_path = Path(job["output_path"])
        out_path.parent.mkdir(parents=True, exist_ok=True)

        with contextlib.redirect_stdout(sys.stderr):
            import numpy as np
            import soundfile as sf
            import torch

            from engine.audio_io import ensure_stereo_f32, prepare_reference_mono, resample_linear, write_audio_file
            from engine.svs_model import extract_bigvgan_mel
            from engine.svs_planner import SVS_SAMPLE_RATE, f0_hz_to_log2_norm, plan_phrase_frames

            ckpt_path = str(job["checkpoint_path"])
            device = str(job.get("device", "auto"))
            warm_hit, load_sec = self.ensure_loaded(ckpt_path, device)
            assert self.device is not None

            t_gen0 = time.perf_counter()
            duration_sec = float(job["duration_sec"])
            bpm = float(job.get("bpm", 120.0))
            notes = job["notes"]
            lyrics = str(job.get("lyrics", ""))
            mode_str = str(job.get("mode", "singing")).strip().lower()
            mode_val = 0 if mode_str == "speech" else 1
            steps = int(job.get("steps", 20))
            guidance_scale = float(job.get("guidance_scale", 2.0))
            solver = str(job.get("solver", "midpoint"))
            seed = int(job.get("seed", 42))
            target_sr = int(job.get("sample_rate", 48000))
            expression_mode = str(job.get("expression_mode", "humanize")).strip().lower()
            humanize = float(job.get("humanize", 0.65))
            source_vocal_path = job.get("source_vocal_path")
            pitch_shift = float(job.get("pitch_shift_semitones", 0.0))

            if source_vocal_path and Path(str(source_vocal_path)).is_file():
                plan, duration_sec = self._extract_svc_features(str(source_vocal_path), lyrics, pitch_shift)
                used_svc = True
            else:
                eff_hum = 0.0 if expression_mode in ("strict", "learned", "flow") else humanize
                plan = plan_phrase_frames(
                    notes,
                    lyrics,
                    duration_sec,
                    bpm=bpm,
                    vibrato_rate_hz=float(job.get("vibrato_rate_hz", 5.5)),
                    vibrato_depth_cents=0.0 if expression_mode in ("learned", "flow") else float(job.get("vibrato_depth_cents", 18.0)),
                    portamento_sec=float(job.get("portamento_sec", 0.045)),
                    humanize=eff_hum,
                    seed=seed,
                    word_boundary_clarity=bool(job.get("word_boundary_clarity", True)),
                )
                used_svc = False

            log2_f0, uv = f0_hz_to_log2_norm(plan.f0_hz)
            ph_ids_t = torch.from_numpy(plan.ph_ids).unsqueeze(0).to(self.device)
            ph_rel_t = torch.from_numpy(plan.ph_rel_pos).unsqueeze(0).to(self.device)
            ph_ldur_t = torch.from_numpy(plan.ph_log_dur).unsqueeze(0).to(self.device)
            log2_f0_t = torch.from_numpy(log2_f0).unsqueeze(0).to(self.device)
            uv_t = torch.from_numpy(uv).unsqueeze(0).to(self.device)

            # Optional Flow-Matching F0 Expression Predictor (`v2`) or L1 Expression Predictor (`v1`)
            expr_ckpt = job.get("expression_checkpoint_path")
            if not used_svc and expression_mode == "flow" and expr_ckpt and Path(str(expr_ckpt)).is_file():
                from engine.svs_planner import SVS_HOP_SEC
                from engine.training.gtsinger_prep import build_score_frame_features

                flow_f0, _ = self._ensure_flow_expr_models(str(expr_ckpt))
                sc_np, _ = build_score_frame_features(notes, plan.n_frames, hop_sec=SVS_HOP_SEC, bpm=bpm)
                sc_t = torch.from_numpy(sc_np).unsqueeze(0).to(self.device)
                amp_dtype_e = torch.bfloat16 if self.device in ("cuda", "xpu") else torch.float32
                ctx_e = (
                    torch.autocast(device_type=self.device, dtype=amp_dtype_e)
                    if self.device in ("cuda", "xpu")
                    else contextlib.nullcontext()
                )
                with torch.inference_mode():
                    with ctx_e:
                        res_st, _ = flow_f0.sample_expression(
                            ph_ids=ph_ids_t,
                            score_cond=sc_t,
                            steps=int(job.get("expr_steps", 16)),
                            cfg_scale=float(job.get("expr_cfg", 1.5)),
                            seed=seed,
                        )
                res_np = res_st[0].detach().cpu().float().numpy()
                expr_strength = float(job.get("expression_strength", humanize if humanize > 0.0 else 0.70))
                voiced = uv > 0.5
                f0_expr = np.where(voiced, plan.f0_hz * (2.0 ** (expr_strength * res_np / 12.0)), 0.0).astype(np.float32)
                log2_f0, uv = f0_hz_to_log2_norm(f0_expr)
                log2_f0_t = torch.from_numpy(log2_f0).unsqueeze(0).to(self.device)
                uv_t = torch.from_numpy(uv).unsqueeze(0).to(self.device)
            elif not used_svc and expression_mode == "learned" and expr_ckpt and Path(str(expr_ckpt)).is_file():
                expr_m = self._ensure_expr_model(str(expr_ckpt))
                log2_f0_t = expr_m.apply_to_log2_f0(
                    ph_ids=ph_ids_t,
                    ph_rel_pos=ph_rel_t,
                    ph_log_dur=ph_ldur_t,
                    note_log2_f0=log2_f0_t,
                    uv_mask=uv_t,
                    strength=float(job.get("expression_strength", 1.0)),
                )

            # Optional zero-shot reference audio timbre mel (2-6s, peak-normalized to training level 0.89)
            ref_mel_t: torch.Tensor | None = None
            ref_audio_path = job.get("reference_audio_path")
            if ref_audio_path and Path(ref_audio_path).is_file():
                ref_arr, ref_sr = sf.read(str(ref_audio_path), dtype="float32", always_2d=False)
                ref_mono = prepare_reference_mono(ref_arr, ref_sr, SVS_SAMPLE_RATE, max_sec=6.0, target_peak=0.89)
                ref_t = torch.from_numpy(ref_mono).unsqueeze(0).to(self.device)
                with torch.inference_mode():
                    ref_mel_t = extract_bigvgan_mel(ref_t, mel_basis=self.mel_basis, hann_window=self.hann_win)

            amp_dtype = torch.bfloat16 if self.device in ("cuda", "xpu") else torch.float32
            use_amp = self.device in ("cuda", "xpu")
            ctx = (
                torch.autocast(device_type=self.device, dtype=amp_dtype)
                if use_amp
                else contextlib.nullcontext()
            )
            with torch.inference_mode():
                with ctx:
                    mel_pred = self.model.sample_mel(
                        ph_ids=ph_ids_t,
                        ph_rel_pos=ph_rel_t,
                        ph_log_dur=ph_ldur_t,
                        log2_f0_norm=log2_f0_t,
                        uv_mask=uv_t,
                        energy=None,
                        mode_id=torch.tensor([mode_val], device=self.device, dtype=torch.long),
                        ref_mel=ref_mel_t,
                        steps=steps,
                        guidance_scale=guidance_scale if ref_mel_t is not None else 1.0,
                        solver=solver,
                        seed=seed,
                    )
                wav_44k = self.vocoder(mel_pred.transpose(1, 2).float()).squeeze(0).squeeze(0).float()

            wav_np = wav_44k.detach().cpu().numpy().astype(np.float32)
            pk = float(np.max(np.abs(wav_np))) + 1e-9
            if pk > 0.95:
                wav_np = wav_np * (0.92 / pk)
            stereo = ensure_stereo_f32(wav_np)
            if target_sr != SVS_SAMPLE_RATE:
                stereo = resample_linear(stereo, SVS_SAMPLE_RATE, target_sr)
            # Match requested duration cleanly
            want_n = int(round(duration_sec * target_sr))
            if want_n > 0:
                if len(stereo) > want_n:
                    stereo = stereo[:want_n]
                elif len(stereo) < want_n:
                    stereo = np.pad(stereo, ((0, want_n - len(stereo)), (0, 0)))

            write_audio_file(out_path, stereo, target_sr, subtype="PCM_24")
            gen_sec = round(time.perf_counter() - t_gen0, 3)

        return {
            "ok": True,
            "output_path": str(out_path),
            "sample_rate": target_sr,
            "duration_sec": round(float(len(stereo)) / float(target_sr), 4),
            "device": self.device,
            "warm_hit": warm_hit,
            "load_sec": load_sec,
            "gen_sec": gen_sec,
            "total_sec": round(time.perf_counter() - t_total0, 3),
            "used_reference_timbre": ref_mel_t is not None,
            "used_svc": used_svc,
            "expression_mode": "svc" if used_svc else expression_mode,
            "warnings": list(plan.warnings),
        }


def main() -> int:
    worker = _WarmSVSWorker()
    if "--serve" in sys.argv:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                job = json.loads(line)
                if job.get("cmd") == "quit":
                    sys.stdout.write(json.dumps({"ok": True, "bye": True}) + "\n")
                    sys.stdout.flush()
                    return 0
                resp = worker.run_job(job)
            except Exception as exc:  # noqa: BLE001
                resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        return 0

    try:
        job = json.loads(sys.stdin.read())
        resp = worker.run_job(job)
    except Exception as exc:  # noqa: BLE001
        resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0 if resp.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
