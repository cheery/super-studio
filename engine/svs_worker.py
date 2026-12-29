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


def calibrate_svs_v3_controls(
    ph_ids: Any,
    uv_mask: Any,
    loud_u: Any | None,
    eff_u: Any | None,
    br_u: Any | None,
) -> tuple[Any | None, Any | None, Any | None]:
    """Map user-space `[0, 1]` perceptual SVS v3 controls onto the model's clean timbre manifold (`BUG-075`).

    Ablation on `finnish_svs_v3.pt` proved:
      - Passing frame-blind `energy` (`has_energy=1`) fights phoneme micro-dynamics (causing hiss on
        unvoiced stops `p,t,k,s,h` or silence gating when `< 0.50`), and flipping `has_*` per-frame
        causes choppy consonant edges.
      - Leaving neural `energy=None` lets the model synthesize 100% smooth, razor-sharp Finnish
        phoneme envelopes while gain-invariant neural `effort ∈ [0.35, 0.92]` and `uv`-masked
        `breathiness ∈ [0.08, 0.56]` shape authentic whisper -> intimate -> belt vocal timbre, and
        the returned `loud_gain` (`[0.36, 1.0]` = `-8.9 dB .. 0 dB`) drives click-free post-vocoder
        dynamic swell!
    """
    import numpy as np

    _ = ph_ids
    uv = np.asarray(uv_mask, dtype=np.float32)
    loud_gain = (
        (10.0 ** ((-8.5 * (1.0 - np.clip(np.asarray(loud_u, dtype=np.float32), 0.0, 1.0))) / 20.0)).astype(np.float32)
        if loud_u is not None
        else None
    )
    eff_np = (
        (0.35 + 0.57 * np.clip(np.asarray(eff_u, dtype=np.float32), 0.0, 1.0)).astype(np.float32)
        if eff_u is not None
        else None
    )
    br_np = (
        (0.08 + 0.48 * np.clip(np.asarray(br_u, dtype=np.float32), 0.0, 1.0)).astype(np.float32) * uv
        if br_u is not None
        else None
    )
    return loud_gain, eff_np, br_np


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
            from engine.svs_planner import (
                SVS_HOP_SEC,
                SVS_SAMPLE_RATE,
                compute_svs_active_window,
                damp_flow_f0_residual,
                f0_hz_to_log2_norm,
                plan_phrase_frames,
                plan_svs_chunks,
                sec_to_svs_frames,
            )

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
            humanize = float(job.get("humanize", 0.35))
            source_vocal_path = job.get("source_vocal_path")
            pitch_shift = float(job.get("pitch_shift_semitones", 0.0))
            expr_ckpt = job.get("expression_checkpoint_path")

            # Optional zero-shot reference audio timbre mel (extracted ONCE & shared across chunks!)
            ref_mel_t: torch.Tensor | None = None
            ref_audio_path = job.get("reference_audio_path")
            if ref_audio_path and Path(ref_audio_path).is_file():
                ref_arr, ref_sr = sf.read(str(ref_audio_path), dtype="float32", always_2d=False)
                ref_mono = prepare_reference_mono(ref_arr, ref_sr, SVS_SAMPLE_RATE, max_sec=6.0, target_peak=0.89)
                ref_t = torch.from_numpy(ref_mono).unsqueeze(0).to(self.device)
                with torch.inference_mode():
                    ref_mel_t = extract_bigvgan_mel(ref_t, mel_basis=self.mel_basis, hann_window=self.hann_win)

            def _apply_c1_fades(arr_1d: np.ndarray, fade_in_s: float, fade_out_s: float, sr_hz: int) -> np.ndarray:
                out = arr_1d.copy()
                n_s = len(out)
                if n_s <= 2:
                    return out
                n_in = min(n_s // 2, max(0, int(round(fade_in_s * sr_hz))))
                if n_in > 1:
                    ramp_in = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, n_in, dtype=np.float32)))).astype(np.float32)
                    out[:n_in] *= ramp_in
                n_out = min(n_s // 2, max(0, int(round(fade_out_s * sr_hz))))
                if n_out > 1:
                    ramp_out = (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, n_out, dtype=np.float32)))).astype(np.float32)
                    out[-n_out:] *= ramp_out
                return out

            def _build_full_controls(total_dur_s: float, n_mel_total: int, ref_uv: np.ndarray | None) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
                mel_sr_hz = float(SVS_SAMPLE_RATE) / float(512)
                voiced_f = (ref_uv > 0.5) if ref_uv is not None else np.ones((n_mel_total,), dtype=bool)
                l_u: np.ndarray | None = None
                e_u: np.ndarray | None = None
                b_u: np.ndarray | None = None
                gl_d: np.ndarray | None = None
                ge_d: np.ndarray | None = None
                gb_d: np.ndarray | None = None

                if bool(job.get("vocal_gesture", False)) and notes:
                    try:
                        from engine.gesture_engine import GestureController
                        from engine.gesture_schema import ScoreNote

                        s_notes = [
                            ScoreNote(
                                start_sec=float(n.get("start_sec", 0.0)),
                                end_sec=float(n.get("end_sec", 0.25)),
                                pitch=int(n.get("pitch", 60)),
                                velocity=float(n.get("velocity", 0.8)),
                            )
                            for n in notes
                        ]
                        gc_ctl = GestureController(device=str(self.device))
                        g_stream = gc_ctl.generate(
                            s_notes,
                            duration_sec=total_dur_s,
                            style="vocal",
                            intensity=float(job.get("vocal_effort", 0.65) if job.get("vocal_effort") is not None else 0.65),
                            expression_strength=float(job.get("expression_strength", 0.8)),
                            seed=seed,
                        )
                        src_x = np.linspace(0.0, 1.0, max(1, g_stream.curves.shape[0]), dtype=np.float64)
                        dst_x = np.linspace(0.0, 1.0, n_mel_total, dtype=np.float64)

                        def _zero_mean_contour(col: np.ndarray, span: float) -> np.ndarray:
                            arr = np.interp(dst_x, src_x, col).astype(np.float32)
                            ref = arr[voiced_f] if (len(voiced_f) == len(arr) and voiced_f.any()) else arr
                            mu = float(np.mean(ref)) if ref.size else 0.5
                            sd = float(np.std(ref)) if ref.size else 1.0
                            if sd < 1e-4:
                                return np.zeros((n_mel_total,), dtype=np.float32)
                            return np.clip((arr - mu) / (2.0 * sd), -1.0, 1.0).astype(np.float32) * float(span)

                        gl_d = _zero_mean_contour(g_stream.curves[:, 1], 0.14)
                        ge_d = _zero_mean_contour(g_stream.curves[:, 2], 0.16)
                        gb_d = _zero_mean_contour(g_stream.curves[:, 3], 0.14)
                        l_u = np.clip(0.55 + gl_d, 0.0, 1.0).astype(np.float32)
                        e_u = np.clip(0.50 + ge_d, 0.0, 1.0).astype(np.float32)
                        b_u = np.clip(0.30 + gb_d, 0.0, 1.0).astype(np.float32)
                    except Exception:
                        pass

                for key_j, name_c in (("vocal_loudness", "loud"), ("vocal_effort", "eff"), ("vocal_breathiness", "br")):
                    raw_v = job.get(key_j)
                    if raw_v is None:
                        continue
                    fv = max(0.0, min(1.0, float(raw_v)))
                    base = np.full((n_mel_total,), fv, dtype=np.float32)
                    if name_c == "loud":
                        l_u = np.clip(base + gl_d, 0.0, 1.0).astype(np.float32) if gl_d is not None else base
                    elif name_c == "eff":
                        e_u = np.clip(base + ge_d, 0.0, 1.0).astype(np.float32) if ge_d is not None else base
                    else:
                        b_u = np.clip(base + gb_d, 0.0, 1.0).astype(np.float32) if gb_d is not None else base

                v_curves = job.get("vocal_curves")
                if isinstance(v_curves, dict) and v_curves:
                    from engine.mixer_dsp import evaluate_automation_samples

                    for c_key, target_arr_name in (("loudness", "loud"), ("effort", "eff"), ("brightness", "eff"), ("breathiness", "br")):
                        segs = v_curves.get(c_key)
                        if not segs:
                            continue
                        ev_arr = evaluate_automation_samples(
                            segs,
                            num_samples=n_mel_total,
                            sample_rate=max(1, int(round(mel_sr_hz))),
                            bpm=bpm,
                            lead_in_sec=0.0,
                            default_value=0.5,
                        )
                        clamped = np.clip(ev_arr, 0.0, 1.0).astype(np.float32)
                        if target_arr_name == "loud":
                            l_u = clamped
                        elif target_arr_name == "eff":
                            e_u = clamped
                        else:
                            b_u = clamped
                return l_u, e_u, b_u

            def _slice_ctrl(arr: np.ndarray | None, total_dur_s: float, s0: float, s1: float, n_dst: int) -> np.ndarray | None:
                if arr is None or len(arr) == 0 or n_dst <= 0:
                    return None
                src_t = np.linspace(0.0, max(1e-4, total_dur_s), len(arr), dtype=np.float64)
                dst_t = np.linspace(s0, s1, n_dst, dtype=np.float64)
                return np.interp(dst_t, src_t, arr).astype(np.float32)

            def _synth_plan(
                plan_obj: Any,
                local_notes: Any,
                chunk_seed: int,
                l_slice: np.ndarray | None,
                e_slice: np.ndarray | None,
                b_slice: np.ndarray | None,
                *,
                is_svc: bool,
            ) -> np.ndarray:
                log2_f0, uv = f0_hz_to_log2_norm(plan_obj.f0_hz)
                ph_ids_t = torch.from_numpy(plan_obj.ph_ids).unsqueeze(0).to(self.device)
                ph_rel_t = torch.from_numpy(plan_obj.ph_rel_pos).unsqueeze(0).to(self.device)
                ph_ldur_t = torch.from_numpy(plan_obj.ph_log_dur).unsqueeze(0).to(self.device)
                log2_f0_t = torch.from_numpy(log2_f0).unsqueeze(0).to(self.device)
                uv_t = torch.from_numpy(uv).unsqueeze(0).to(self.device)

                if not is_svc and expression_mode == "flow" and expr_ckpt and Path(str(expr_ckpt)).is_file():
                    from engine.training.gtsinger_prep import build_score_frame_features

                    flow_f0, _ = self._ensure_flow_expr_models(str(expr_ckpt))
                    sc_np, _ = build_score_frame_features(local_notes, plan_obj.n_frames, hop_sec=SVS_HOP_SEC, bpm=bpm)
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
                                seed=chunk_seed,
                            )
                    raw_res_np = res_st[0].detach().cpu().float().numpy()
                    # SPEC-093: damp extreme flow pitch swoops on fast notes (< 240 ms) & clamp spikes
                    res_np = damp_flow_f0_residual(raw_res_np, local_notes, plan_obj.n_frames, hop_sec=SVS_HOP_SEC)
                    expr_strength = float(job.get("expression_strength", humanize if humanize > 0.0 else 0.55))
                    voiced = uv > 0.5
                    f0_expr = np.where(voiced, plan_obj.f0_hz * (2.0 ** (expr_strength * res_np / 12.0)), 0.0).astype(np.float32)
                    log2_f0, uv = f0_hz_to_log2_norm(f0_expr)
                    log2_f0_t = torch.from_numpy(log2_f0).unsqueeze(0).to(self.device)
                    uv_t = torch.from_numpy(uv).unsqueeze(0).to(self.device)
                elif not is_svc and expression_mode == "learned" and expr_ckpt and Path(str(expr_ckpt)).is_file():
                    expr_m = self._ensure_expr_model(str(expr_ckpt))
                    log2_f0_t = expr_m.apply_to_log2_f0(
                        ph_ids=ph_ids_t,
                        ph_rel_pos=ph_rel_t,
                        ph_log_dur=ph_ldur_t,
                        note_log2_f0=log2_f0_t,
                        uv_mask=uv_t,
                        strength=float(job.get("expression_strength", 1.0)),
                    )

                loud_gain_np, eff_np, br_np = calibrate_svs_v3_controls(plan_obj.ph_ids, uv, l_slice, e_slice, b_slice)
                eff_t = torch.from_numpy(eff_np).unsqueeze(0).to(self.device) if eff_np is not None else None
                br_t = torch.from_numpy(br_np).unsqueeze(0).to(self.device) if br_np is not None else None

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
                            effort=eff_t,
                            breathiness=br_t,
                            mode_id=torch.tensor([mode_val], device=self.device, dtype=torch.long),
                            ref_mel=ref_mel_t,
                            steps=steps,
                            guidance_scale=guidance_scale if ref_mel_t is not None else 1.0,
                            solver=solver,
                            seed=chunk_seed,
                        )
                    wav_44k = self.vocoder(mel_pred.transpose(1, 2).float()).squeeze(0).squeeze(0).float()

                w_np = wav_44k.detach().cpu().numpy().astype(np.float32)
                if loud_gain_np is not None and len(w_np) > 0:
                    gx = np.linspace(0.0, 1.0, len(loud_gain_np), dtype=np.float64)
                    wx = np.linspace(0.0, 1.0, len(w_np), dtype=np.float64)
                    w_np = (w_np * np.interp(wx, gx, loud_gain_np).astype(np.float32)).astype(np.float32)
                return w_np

            all_plan_warnings: list[str] = []
            active_duration_sec = duration_sec
            tail_trimmed = False
            num_chunks = 1

            if source_vocal_path and Path(str(source_vocal_path)).is_file():
                plan, duration_sec = self._extract_svc_features(str(source_vocal_path), lyrics, pitch_shift)
                active_duration_sec = duration_sec
                used_svc = True
                _, uv0 = f0_hz_to_log2_norm(plan.f0_hz)
                l_full, e_full, b_full = _build_full_controls(duration_sec, int(plan.n_frames), uv0)
                wav_np = _synth_plan(plan, notes, seed, l_full, e_full, b_full, is_svc=True)
                all_plan_warnings.extend(list(plan.warnings))
            else:
                used_svc = False
                eff_hum = 0.0 if expression_mode in ("strict", "learned", "flow") else humanize
                vib_depth = 0.0 if expression_mode in ("learned", "flow") else float(job.get("vibrato_depth_cents", 10.0))
                port_s = float(job.get("portamento_sec", 0.030))
                vib_rate = float(job.get("vibrato_rate_hz", 5.5))
                wb_clarity = bool(job.get("word_boundary_clarity", True))

                # SPEC-093 Upgrades 2 & 3: trim empty trailing bars & chunk long phrases at natural breath gaps!
                active_duration_sec, tail_trimmed = compute_svs_active_window(notes, duration_sec, bpm=bpm)
                chunks = plan_svs_chunks(notes, lyrics, active_duration_sec, bpm=bpm)
                num_chunks = len(chunks)

                full_n_44k = max(1, int(round(duration_sec * SVS_SAMPLE_RATE)))
                wav_np = np.zeros((full_n_44k,), dtype=np.float32)

                # Pre-evaluate continuous full-phrase v3 controls once so they never step across chunk seams
                n_mel_full = sec_to_svs_frames(active_duration_sec)
                l_full, e_full, b_full = _build_full_controls(active_duration_sec, n_mel_full, None)

                for ch in chunks:
                    c_seed = seed + ch.chunk_index * 997
                    plan_c = plan_phrase_frames(
                        ch.notes_local,
                        ch.lyrics_text,
                        ch.duration_sec,
                        bpm=bpm,
                        vibrato_rate_hz=vib_rate,
                        vibrato_depth_cents=vib_depth,
                        portamento_sec=port_s,
                        humanize=eff_hum,
                        seed=c_seed,
                        word_boundary_clarity=wb_clarity,
                    )
                    for w in plan_c.warnings:
                        if w not in all_plan_warnings:
                            all_plan_warnings.append(w)

                    l_sl = _slice_ctrl(l_full, active_duration_sec, ch.start_sec, ch.end_sec, int(plan_c.n_frames))
                    e_sl = _slice_ctrl(e_full, active_duration_sec, ch.start_sec, ch.end_sec, int(plan_c.n_frames))
                    b_sl = _slice_ctrl(b_full, active_duration_sec, ch.start_sec, ch.end_sec, int(plan_c.n_frames))

                    ch_wav = _synth_plan(plan_c, ch.notes_local, c_seed, l_sl, e_sl, b_sl, is_svc=False)
                    # Fit exact chunk sample span and apply smooth C^1 raised-cosine edge fades
                    want_ch_n = max(1, int(round(ch.duration_sec * SVS_SAMPLE_RATE)))
                    if len(ch_wav) > want_ch_n:
                        ch_wav = ch_wav[:want_ch_n]
                    is_last_chunk = ch.chunk_index == num_chunks - 1
                    f_out = max(ch.fade_out_sec, 0.120) if (is_last_chunk and tail_trimmed) else ch.fade_out_sec
                    ch_wav = _apply_c1_fades(ch_wav, ch.fade_in_sec, f_out, SVS_SAMPLE_RATE)

                    dst_s = max(0, int(round(ch.start_sec * SVS_SAMPLE_RATE)))
                    dst_e = min(full_n_44k, dst_s + len(ch_wav))
                    if dst_e > dst_s:
                        wav_np[dst_s:dst_e] += ch_wav[: dst_e - dst_s]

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
            "active_duration_sec": round(float(active_duration_sec), 4),
            "tail_trimmed": bool(tail_trimmed),
            "num_chunks": int(num_chunks),
            "device": self.device,
            "warm_hit": warm_hit,
            "load_sec": load_sec,
            "gen_sec": gen_sec,
            "total_sec": round(time.perf_counter() - t_total0, 3),
            "used_reference_timbre": ref_mel_t is not None,
            "used_svc": used_svc,
            "expression_mode": "svc" if used_svc else expression_mode,
            "warnings": all_plan_warnings,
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
