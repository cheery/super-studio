#!/usr/bin/env python3
"""Persistent Warm Inference Worker for `WRK-007-light` ~58.5M Polyphonic MIDI-to-Stem Synth (`engine/stem_worker.py`).

Runs inside the local GPU/XPU Python environment (`--serve` stdin/stdout JSON-lines protocol),
keeping `StemFlowModel` (~58.5M) + frozen NVIDIA `BigVGAN-v2` hot in `< 1.2 GB` VRAM concurrently
alongside `FinnishSVSEngine` (`79M`) on Intel Arc XPU / CUDA / CPU.
"""
from __future__ import annotations

import contextlib
import gc
import json
import os
import sys
import time
import types
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _pick_device(requested: str = "auto") -> str:
    import torch

    req = requested.strip().lower()
    if req in ("cuda", "xpu", "cpu"):
        return req
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch, "xpu") and torch.xpu.is_available():
        return "xpu"
    return "cpu"


def _resolve_bigvgan_root() -> Path | None:
    env_p = os.environ.get("SUPER_STUDIO_BIGVGAN_ROOT", "").strip()
    cands = [
        Path(env_p).expanduser() if env_p else None,
        REPO_ROOT / ".venvs" / "repos" / "BigVGAN",
        Path.home() / "BigVGAN",
        Path("/opt/BigVGAN"),
    ]
    for c in cands:
        if c is not None and (c / "bigvgan.py").is_file():
            return c
    return None


class StemWorkerState:
    def __init__(self) -> None:
        self.model: Any = None
        self.vocoder: Any = None
        self.checkpoint_path: str | None = None
        self.device: str | None = None
        self.mel_basis: Any = None
        self.hann_win: Any = None

    def ensure_loaded(self, checkpoint_path: str, device: str) -> tuple[bool, float]:
        import torch

        from engine.stem_model import StemFlowConfig, StemFlowModel
        from engine.svs_model import build_slaney_mel_basis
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
        cfg = StemFlowConfig.from_dict(ck.get("config") or {})
        model = StemFlowModel(cfg)
        state = ck.get("state_dict") or ck.get("ema_model") or ck.get("model")
        if state is None:
            raise RuntimeError(f"Stem checkpoint {norm_ckpt!r} missing `state_dict`")
        model.load_state_dict(state, strict=True)
        model = model.eval().to(eff_dev)

        if self.vocoder is None or self.device != eff_dev:
            bg_root = _resolve_bigvgan_root()
            if bg_root is not None and str(bg_root) not in sys.path:
                sys.path.insert(0, str(bg_root))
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
            import bigvgan  # type: ignore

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

    def _render_window(
        self,
        notes: list[dict[str, Any]],
        win_start_sec: float,
        win_dur_sec: float,
        *,
        inst_id: int,
        is_drum: bool = False,
        ref_mel_t: Any,
        context_wav_44k: Any = None,
        steps: int,
        guidance_scale: float,
        seed: int,
    ) -> Any:
        import numpy as np
        import torch

        from engine.stem_planner import rasterize_midi_roll
        from engine.svs_model import extract_bigvgan_mel
        from engine.svs_planner import SVS_SAMPLE_RATE

        rel_notes = []
        for nt in notes:
            s0, s1 = float(nt["start_sec"]), float(nt["end_sec"])
            if s1 <= win_start_sec + 0.005 or s0 >= win_start_sec + win_dur_sec - 0.005:
                continue
            nd: dict[str, Any] = {
                "start_sec": max(0.0, s0 - win_start_sec),
                "end_sec": min(win_dur_sec, s1 - win_start_sec),
                "pitch": int(nt["pitch"]),
                "velocity": float(nt.get("velocity", 0.8)),
            }
            if nt.get("shells"):
                nd["shells"] = nt["shells"]
            rel_notes.append(nd)
        rf = rasterize_midi_roll(rel_notes, win_dur_sec, allow_empty=True, is_drum=is_drum)
        roll_t = torch.from_numpy(rf.roll_cond).unsqueeze(0).to(self.device)
        inst_t = torch.tensor([inst_id], dtype=torch.long, device=self.device)
        mpe_t = None
        if (
            getattr(self.model.cfg, "use_mpe", False)
            and rf.mpe_cond is not None
            and float(rf.mpe_cond[:, -1].max()) > 0.0
        ):
            mpe_t = torch.from_numpy(rf.mpe_cond).unsqueeze(0).to(self.device)

        ctx_mel_t = None
        if getattr(self.model.cfg, "use_context", False) and context_wav_44k is not None:
            i0 = max(0, int(round(win_start_sec * SVS_SAMPLE_RATE)))
            n_w = max(1, int(round(win_dur_sec * SVS_SAMPLE_RATE)))
            seg_ctx = np.zeros(n_w, dtype=np.float32)
            if i0 < len(context_wav_44k):
                avail = min(n_w, len(context_wav_44k) - i0)
                if avail > 0:
                    seg_ctx[:avail] = context_wav_44k[i0 : i0 + avail]
            pk_c = float(np.max(np.abs(seg_ctx))) if len(seg_ctx) else 0.0
            if pk_c > 1e-4:
                seg_ctx = (seg_ctx * (0.89 / pk_c)).astype(np.float32)
                with torch.inference_mode():
                    cm = extract_bigvgan_mel(
                        torch.from_numpy(seg_ctx).unsqueeze(0).to(self.device),
                        mel_basis=self.mel_basis,
                        hann_window=self.hann_win,
                    )
                t_roll = int(roll_t.shape[1])
                t_cm = int(cm.shape[1])
                if t_cm > t_roll:
                    cm = cm[:, :t_roll, :]
                elif t_cm < t_roll:
                    pad_cm = torch.full((1, t_roll - t_cm, cm.shape[2]), -11.5, device=cm.device, dtype=cm.dtype)
                    cm = torch.cat([cm, pad_cm], dim=1)
                ctx_mel_t = cm

        amp_dtype = torch.bfloat16 if self.device in ("cuda", "xpu") else torch.float32
        ctx = (
            torch.autocast(device_type=self.device, dtype=amp_dtype)
            if self.device in ("cuda", "xpu")
            else contextlib.nullcontext()
        )
        with torch.inference_mode():
            with ctx:
                mel = self.model.sample_mel(
                    roll_cond=roll_t,
                    inst_id=inst_t,
                    ref_mel=ref_mel_t,
                    mpe_cond=mpe_t,
                    context_mel=ctx_mel_t,
                    steps=steps,
                    guidance_scale=guidance_scale,
                    seed=seed,
                )
            wav_44k = self.vocoder(mel.transpose(1, 2).float()).squeeze(0).squeeze(0).float()
        return wav_44k.detach().cpu().numpy().astype(np.float32)

    def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        t_total0 = time.perf_counter()
        out_path = Path(job["output_path"])
        out_path.parent.mkdir(parents=True, exist_ok=True)

        with contextlib.redirect_stdout(sys.stderr):
            import numpy as np
            import soundfile as sf
            import torch

            from engine.audio_io import ensure_stereo_f32, prepare_reference_mono, resample_linear, write_audio_file
            from engine.mixer_dsp import apply_stem_rumble_hpf
            from engine.stem_planner import STEM_INST_TO_ID
            from engine.svs_model import extract_bigvgan_mel
            from engine.svs_planner import SVS_SAMPLE_RATE

            warm_hit, load_sec = self.ensure_loaded(str(job["checkpoint_path"]), str(job.get("device", "auto")))
            t_gen0 = time.perf_counter()

            core_dur = float(job["core_duration_sec"])
            tail_sec = max(0.0, float(job.get("tail_sec", 1.5)))
            total_dur = core_dur + tail_sec
            inst_class = str(job.get("instrument", "piano")).strip().lower()
            inst_id = STEM_INST_TO_ID.get(inst_class, 0)
            if inst_id >= int(self.model.cfg.n_instruments):
                raise ValueError(
                    f"Instrument `{inst_class}` (id={inst_id}) requires `stem_synth_v2` "
                    f"(loaded checkpoint supports only {self.model.cfg.n_instruments} instruments)"
                )
            is_drum = inst_class == "drums"
            notes = list(job["notes"])
            steps = int(job.get("steps", 24))
            guidance_scale = float(job.get("guidance_scale", 2.0))
            seed = int(job.get("seed", 42))
            target_sr = int(job.get("sample_rate", 48000))

            # Optional 2-5s zero-shot instrument timbre reference (peak-normalized to training level 0.89)
            ref_mel_t = None
            ref_audio_path = job.get("reference_audio_path")
            if ref_audio_path and Path(str(ref_audio_path)).is_file():
                ref_arr, ref_sr = sf.read(str(ref_audio_path), dtype="float32", always_2d=False)
                ref_mono = prepare_reference_mono(ref_arr, ref_sr, SVS_SAMPLE_RATE, max_sec=5.0, target_peak=0.89)
                with torch.inference_mode():
                    ref_mel_t = extract_bigvgan_mel(
                        torch.from_numpy(ref_mono).unsqueeze(0).to(self.device),
                        mel_basis=self.mel_basis,
                        hann_window=self.hann_win,
                    )

            # Optional time-aligned sibling-band context audio (`WRK-007-full` / `SPEC-072`)
            ctx_wav_44k = None
            ctx_audio_path = job.get("context_audio_path")
            if ctx_audio_path and Path(str(ctx_audio_path)).is_file() and getattr(self.model.cfg, "use_context", False):
                ctx_arr, ctx_sr = sf.read(str(ctx_audio_path), dtype="float32", always_2d=False)
                ctx_mono = ctx_arr.mean(axis=1).astype(np.float32) if ctx_arr.ndim == 2 else ctx_arr.astype(np.float32)
                if int(ctx_sr) != SVS_SAMPLE_RATE and len(ctx_mono) > 1:
                    ctx_mono = resample_linear(ctx_mono[:, None], int(ctx_sr), SVS_SAMPLE_RATE)[:, 0].astype(np.float32)
                ctx_wav_44k = ctx_mono

            # Seamless long-form overlap-add if clip > 22s, else single unbroken pass!
            max_win = 20.0
            overlap = 2.5
            if total_dur <= 22.0:
                wav_np = self._render_window(
                    notes, 0.0, total_dur,
                    inst_id=inst_id, is_drum=is_drum, ref_mel_t=ref_mel_t, context_wav_44k=ctx_wav_44k,
                    steps=steps, guidance_scale=guidance_scale, seed=seed,
                )
            else:
                total_samps = int(round(total_dur * SVS_SAMPLE_RATE))
                acc = np.zeros(total_samps, dtype=np.float64)
                wsum = np.zeros(total_samps, dtype=np.float64)
                stride = max_win - overlap
                win_idx = 0
                cur = 0.0
                while cur < total_dur - 0.5:
                    wdur = min(max_win, total_dur - cur)
                    if wdur < 1.0:
                        break
                    seg = self._render_window(
                        notes, cur, wdur,
                        inst_id=inst_id, is_drum=is_drum, ref_mel_t=ref_mel_t, context_wav_44k=ctx_wav_44k,
                        steps=steps, guidance_scale=guidance_scale, seed=seed + win_idx,
                    )
                    i0 = int(round(cur * SVS_SAMPLE_RATE))
                    n_s = min(len(seg), total_samps - i0)
                    win_env = np.ones(n_s, dtype=np.float64)
                    ov_n = min(int(round(overlap * SVS_SAMPLE_RATE)), n_s // 2)
                    if cur > 0.0 and ov_n > 1:
                        t_in = np.linspace(0.0, np.pi, ov_n, dtype=np.float64)
                        win_env[:ov_n] *= 0.5 * (1.0 - np.cos(t_in))
                    if cur + wdur < total_dur - 0.05 and ov_n > 1:
                        t_out = np.linspace(0.0, np.pi, ov_n, dtype=np.float64)
                        win_env[-ov_n:] *= 0.5 * (1.0 + np.cos(t_out))
                    acc[i0 : i0 + n_s] += seg[:n_s].astype(np.float64) * win_env
                    wsum[i0 : i0 + n_s] += win_env
                    cur += stride
                    win_idx += 1
                wav_np = np.where(wsum > 1e-6, acc / np.maximum(wsum, 1e-6), 0.0).astype(np.float32)

            # Strip subsonic DC & URMP room/HVAC rumble below the instrument's physical register (`BUG-079`)
            wav_np = apply_stem_rumble_hpf(wav_np, SVS_SAMPLE_RATE, inst_class)

            # Peak safety + smooth tail fade-out
            pk = float(np.max(np.abs(wav_np))) + 1e-9
            if pk > 0.95:
                wav_np = wav_np * (0.92 / pk)
            if tail_sec > 0.05:
                fade_s = min(0.25, tail_sec * 0.45)
                fade_n = min(len(wav_np) // 2, int(round(fade_s * SVS_SAMPLE_RATE)))
                if fade_n > 1:
                    t_out = np.linspace(0.0, np.pi, fade_n, dtype=np.float32)
                    wav_np = wav_np.copy()
                    wav_np[-fade_n:] *= 0.5 * (1.0 + np.cos(t_out))

            stereo = ensure_stereo_f32(wav_np)
            if target_sr != SVS_SAMPLE_RATE:
                stereo = resample_linear(stereo, SVS_SAMPLE_RATE, target_sr)
            write_audio_file(out_path, stereo, target_sr, subtype="PCM_24")

            gen_sec = round(time.perf_counter() - t_gen0, 3)
            return {
                "ok": True,
                "output_path": str(out_path),
                "sample_rate": target_sr,
                "duration_sec": round(float(len(stereo)) / float(target_sr), 4),
                "tail_sec": round(tail_sec, 4),
                "instrument": inst_class,
                "device": self.device,
                "model_v2": bool(getattr(self.model.cfg, "use_mpe", False) or getattr(self.model.cfg, "use_context", False)),
                "used_context": bool(ctx_wav_44k is not None),
                "warm_hit": warm_hit,
                "load_sec": load_sec,
                "gen_sec": gen_sec,
                "total_sec": round(time.perf_counter() - t_total0, 3),
            }


def main() -> int:
    serve = "--serve" in sys.argv[1:]
    state = StemWorkerState()
    if serve:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                job = json.loads(line)
                resp = state.run_job(job)
            except Exception as exc:  # noqa: BLE001
                resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        return 0
    raw = sys.stdin.read().strip()
    if not raw:
        return 1
    try:
        resp = state.run_job(json.loads(raw))
    except Exception as exc:  # noqa: BLE001
        resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
    return 0 if resp.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
