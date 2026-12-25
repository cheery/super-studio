"""Lightweight ~58M Polyphonic MIDI-to-Stem Flow-Matching Synth (`engine/stem_model.py`).

Implements Spec 011 Seam B (`WRK-007-light`):
  - Reuses the exact proven `HybridDiTBlock`, `ZeroShotTimbreEncoder`, `ConvNeXt1DBlock`, and
    `BigVGAN-v2` 44.1 kHz / 128-mel extractor from `engine/svs_model.py`.
  - Takes polyphonic 88-key MIDI piano-roll frames `[B, T, 268]` + `instrument_id [B]` +
    optional 2-4 s zero-shot reference stem mel `[B, T_ref, 128]`.
  - Runs in `< 1.2 GB` VRAM on local Intel Arc XPU concurrently alongside `FinnishSVSModel` (79M).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

import torch
import torch.nn as nn

from engine.stem_planner import STEM_COND_DIM, STEM_INSTRUMENTS, STEM_INSTRUMENTS_V1, STEM_MPE_DIM
from engine.svs_model import (
    ConvNeXt1DBlock,
    FinnishSVSConfig,
    HybridDiTBlock,
    SinusoidalTimestepEmbed,
    ZeroShotTimbreEncoder,
    _build_rope_cache,
)
from engine.svs_planner import SVS_N_MELS


@dataclass(frozen=True)
class StemFlowConfig:
    """Hyperparameters for `StemFlowModel` (`v1`: 12 classes ~58.5M; `v2`: 13 classes + MPE + Band Context ~59.0M)."""

    n_instruments: int = len(STEM_INSTRUMENTS_V1)
    cond_dim: int = STEM_COND_DIM
    n_mels: int = SVS_N_MELS
    d_model: int = 512
    n_layers: int = 10
    n_heads: int = 8
    ffn_hidden: int = 1368
    adaln_bottleneck: int = 256
    conv_kernel: int = 7
    timbre_layers: int = 4
    timbre_tokens: int = 16
    cross_attn_every: int = 2
    dropout: float = 0.05
    mel_mean: float = -6.5
    mel_std: float = 3.2
    use_mpe: bool = False
    mpe_dim: int = STEM_MPE_DIM
    use_context: bool = False

    @classmethod
    def default_60m(cls) -> "StemFlowConfig":
        return cls()

    @classmethod
    def default_v2(cls) -> "StemFlowConfig":
        return cls(n_instruments=len(STEM_INSTRUMENTS), use_mpe=True, use_context=True)

    @classmethod
    def tiny_test(cls, *, v2: bool = False) -> "StemFlowConfig":
        return cls(
            n_instruments=len(STEM_INSTRUMENTS) if v2 else len(STEM_INSTRUMENTS_V1),
            d_model=64,
            n_layers=2,
            n_heads=4,
            ffn_hidden=128,
            adaln_bottleneck=32,
            timbre_layers=2,
            timbre_tokens=4,
            dropout=0.0,
            use_mpe=v2,
            use_context=v2,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StemFlowConfig":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class StemFlowModel(nn.Module):
    """~58.5M Hybrid ConvNeXt+RoPE Flow-Matching Polyphonic MIDI-to-Stem Synthesizer."""

    def __init__(self, cfg: StemFlowConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or StemFlowConfig.default_60m()
        d = self.cfg.d_model

        self.register_buffer("mel_mean", torch.tensor(float(self.cfg.mel_mean), dtype=torch.float32))
        self.register_buffer("mel_std", torch.tensor(float(self.cfg.mel_std), dtype=torch.float32))

        # Frame-level polyphonic piano-roll conditioning encoder
        self.roll_proj = nn.Linear(self.cfg.cond_dim, d)
        self.mpe_proj: nn.Linear | None = None
        if self.cfg.use_mpe:
            self.mpe_proj = nn.Linear(self.cfg.mpe_dim, d)
            nn.init.zeros_(self.mpe_proj.weight)
            nn.init.zeros_(self.mpe_proj.bias)
        self.context_proj: nn.Sequential | None = None
        if self.cfg.use_context:
            cp_out = nn.Linear(d, d)
            nn.init.zeros_(cp_out.weight)
            nn.init.zeros_(cp_out.bias)
            self.context_proj = nn.Sequential(nn.Linear(self.cfg.n_mels + 1, d), nn.SiLU(), cp_out)
        self.cond_convs = nn.ModuleList([ConvNeXt1DBlock(d, kernel_size=self.cfg.conv_kernel, mult=2) for _ in range(2)])
        self.cond_norm = nn.LayerNorm(d, eps=1e-6)

        # Global conditioning: timestep + instrument class (+ 1 null class for CFG) + optional zero-shot timbre
        self.time_emb = SinusoidalTimestepEmbed(d)
        self.inst_emb = nn.Embedding(self.cfg.n_instruments + 1, d)  # last id = null instrument for CFG
        dit_cfg = FinnishSVSConfig(
            n_mels=self.cfg.n_mels,
            d_model=d,
            n_layers=self.cfg.n_layers,
            n_heads=self.cfg.n_heads,
            ffn_hidden=self.cfg.ffn_hidden,
            adaln_bottleneck=self.cfg.adaln_bottleneck,
            conv_kernel=self.cfg.conv_kernel,
            timbre_layers=self.cfg.timbre_layers,
            timbre_tokens=self.cfg.timbre_tokens,
            cross_attn_every=self.cfg.cross_attn_every,
            dropout=self.cfg.dropout,
        )
        self.timbre_encoder = ZeroShotTimbreEncoder(dit_cfg)
        self.null_timbre_vec = nn.Parameter(torch.zeros(1, d))
        self.null_timbre_mem = nn.Parameter(torch.zeros(1, self.cfg.timbre_tokens, d))

        self.x_in_proj = nn.Linear(self.cfg.n_mels + d, d)
        self.blocks = nn.ModuleList(
            [
                HybridDiTBlock(dit_cfg, use_cross_attn=((i % self.cfg.cross_attn_every) == 1))
                for i in range(self.cfg.n_layers)
            ]
        )
        self.final_norm = nn.LayerNorm(d, elementwise_affine=False, eps=1e-6)
        self.final_adaln = nn.Sequential(nn.SiLU(), nn.Linear(d, 2 * d))
        nn.init.zeros_(self.final_adaln[-1].weight)
        nn.init.zeros_(self.final_adaln[-1].bias)
        self.out_proj = nn.Linear(d, self.cfg.n_mels)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def normalize_mel(self, mel: torch.Tensor) -> torch.Tensor:
        return (mel - self.mel_mean.to(mel.dtype)) / self.mel_std.to(mel.dtype)

    def denormalize_mel(self, norm_mel: torch.Tensor) -> torch.Tensor:
        return norm_mel * self.mel_std.to(norm_mel.dtype) + self.mel_mean.to(norm_mel.dtype)

    def load_v1_warmstart(self, v1_state: Mapping[str, torch.Tensor]) -> list[str]:
        """Warm-start a `v2` (`13`-class + MPE + Context) model from a `v1` (`12`-class) state dict with bit-exact step-0 identity."""
        cur = self.state_dict()
        loaded_keys: list[str] = []
        skipped: list[str] = []
        for k, v in v1_state.items():
            if k == "inst_emb.weight" and k in cur and v.shape[0] < cur[k].shape[0]:
                # Copy 12 pitched classes verbatim, initialize new `drums` row(s) from mean, preserve `null_inst` at last row!
                n_old = v.shape[0] - 1
                n_new = cur[k].shape[0] - 1
                with torch.no_grad():
                    new_w = cur[k].clone()
                    new_w[:n_old] = v[:n_old].to(new_w.dtype)
                    mean_emb = v[:n_old].mean(dim=0, keepdim=True).to(new_w.dtype)
                    new_w[n_old:n_new] = mean_emb
                    new_w[n_new] = v[n_old].to(new_w.dtype)
                    cur[k] = new_w
                loaded_keys.append(k)
            elif k in cur and cur[k].shape == v.shape:
                cur[k] = v.to(cur[k].dtype)
                loaded_keys.append(k)
            else:
                skipped.append(k)
        self.load_state_dict(cur, strict=True)
        zero_init = [k for k in cur if k not in loaded_keys]
        return zero_init

    def encode_roll_cond(
        self,
        roll_cond: torch.Tensor,
        frame_mask: torch.Tensor | None = None,
        *,
        mpe_cond: torch.Tensor | None = None,
        context_mel: torch.Tensor | None = None,
        has_context: torch.Tensor | None = None,
    ) -> torch.Tensor:
        w_dtype = self.roll_proj.weight.dtype
        h = self.roll_proj(roll_cond.to(w_dtype))
        if self.mpe_proj is not None and mpe_cond is not None:
            h = h + self.mpe_proj(mpe_cond.to(w_dtype))
        if self.context_proj is not None and context_mel is not None:
            B, T, _ = roll_cond.shape
            ctx_norm = self.normalize_mel(context_mel).to(w_dtype)
            if has_context is None:
                hc = torch.ones((B, T, 1), device=roll_cond.device, dtype=w_dtype)
            else:
                hc = has_context.to(w_dtype).view(B, -1, 1).expand(B, T, 1)
            h = h + self.context_proj(torch.cat([ctx_norm * hc, hc], dim=-1))
        for blk in self.cond_convs:
            h = blk(h, mask=frame_mask)
        return self.cond_norm(h)

    def encode_timbre(
        self,
        ref_mel: torch.Tensor | None,
        ref_mask: torch.Tensor | None,
        batch_size: int,
        device: torch.device,
        dtype: torch.dtype,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        if ref_mel is None:
            return (
                self.null_timbre_vec.to(device=device, dtype=dtype).expand(batch_size, -1),
                self.null_timbre_mem.to(device=device, dtype=dtype).expand(batch_size, -1, -1),
            )
        return self.timbre_encoder(ref_mel.to(dtype), ref_mask=ref_mask)

    def predict_velocity(
        self,
        x_t: torch.Tensor,
        t: torch.Tensor,
        cond_h: torch.Tensor,
        timbre_vec: torch.Tensor,
        timbre_mem: torch.Tensor,
        inst_id: torch.Tensor,
        frame_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        B, T, _ = x_t.shape
        x = self.x_in_proj(torch.cat([x_t, cond_h], dim=-1))
        cond_vec = self.time_emb(t) + self.inst_emb(inst_id) + timbre_vec
        cos, sin = _build_rope_cache(T, self.cfg.d_model // self.cfg.n_heads, x.device, x.dtype)
        for blk in self.blocks:
            x = blk(x, cond_vec, cos, sin, attn_mask=frame_mask, timbre_mem=timbre_mem)
        shift_f, scale_f = self.final_adaln(cond_vec).unsqueeze(1).chunk(2, dim=-1)
        x = self.final_norm(x) * (1.0 + scale_f) + shift_f
        return self.out_proj(x)

    def compute_cfm_loss(
        self,
        *,
        target_mel: torch.Tensor,  # [B, T, 128]
        roll_cond: torch.Tensor,  # [B, T, 268]
        active_mask: torch.Tensor,  # [B, T]
        inst_id: torch.Tensor,  # [B]
        frame_mask: torch.Tensor,  # [B, T]
        ref_mel: torch.Tensor | None = None,
        ref_mask: torch.Tensor | None = None,
        mpe_cond: torch.Tensor | None = None,
        context_mel: torch.Tensor | None = None,
        has_context: torch.Tensor | None = None,
        timbre_drop_prob: float = 0.25,
        inst_drop_prob: float = 0.10,
        mpe_drop_prob: float = 0.25,
        context_drop_prob: float = 0.35,
        active_weight: float = 1.5,
    ) -> dict[str, torch.Tensor]:
        B, T, _ = target_mel.shape
        device, dtype = target_mel.device, target_mel.dtype

        x0 = self.normalize_mel(target_mel)
        x1 = torch.randn_like(x0)
        t = torch.sigmoid(torch.randn((B,), device=device, dtype=torch.float32)).clamp(1e-4, 1.0 - 1e-4).to(dtype)
        x_t = (1.0 - t.view(B, 1, 1)) * x0 + t.view(B, 1, 1) * x1
        target_v = x1 - x0

        eff_mpe = mpe_cond
        if eff_mpe is not None and self.training and mpe_drop_prob > 0.0:
            keep_m = (torch.rand((B, 1, 1), device=device) >= mpe_drop_prob).to(eff_mpe.dtype)
            eff_mpe = eff_mpe * keep_m

        eff_hc = has_context
        if context_mel is not None:
            if eff_hc is None:
                eff_hc = torch.ones((B, T), device=device, dtype=dtype)
            if self.training and context_drop_prob > 0.0:
                keep_c = (torch.rand((B, 1), device=device) >= context_drop_prob).to(eff_hc.dtype)
                eff_hc = eff_hc * keep_c

        cond_h = self.encode_roll_cond(
            roll_cond,
            frame_mask=frame_mask,
            mpe_cond=eff_mpe,
            context_mel=context_mel,
            has_context=eff_hc,
        )
        ref_norm = self.normalize_mel(ref_mel) if ref_mel is not None else None
        timbre_vec, timbre_mem = self.encode_timbre(ref_norm, ref_mask, B, device, dtype)

        null_v = self.null_timbre_vec.to(device=device, dtype=dtype).expand(B, -1)
        null_m = self.null_timbre_mem.to(device=device, dtype=dtype).expand(B, -1, -1)
        drop_t = torch.zeros((B,), device=device, dtype=torch.bool)
        if ref_mask is not None:
            drop_t = drop_t | (ref_mask.sum(dim=1) <= 0.5)
        if self.training and timbre_drop_prob > 0.0:
            drop_t = drop_t | (torch.rand((B,), device=device) < timbre_drop_prob)
        if drop_t.any():
            timbre_vec = torch.where(drop_t.view(B, 1), null_v, timbre_vec)
            timbre_mem = torch.where(drop_t.view(B, 1, 1), null_m, timbre_mem)

        eff_inst = inst_id
        if self.training and inst_drop_prob > 0.0:
            drop_i = torch.rand((B,), device=device) < inst_drop_prob
            null_inst = torch.full_like(inst_id, self.cfg.n_instruments)
            eff_inst = torch.where(drop_i, null_inst, inst_id)
            if drop_i.any():
                timbre_vec = torch.where(drop_i.view(B, 1), null_v, timbre_vec)
                timbre_mem = torch.where(drop_i.view(B, 1, 1), null_m, timbre_mem)

        pred_v = self.predict_velocity(x_t, t, cond_h, timbre_vec, timbre_mem, eff_inst, frame_mask=frame_mask)
        diff = pred_v.float() - target_v.float()
        w = frame_mask.float() * (1.0 + (active_weight - 1.0) * active_mask.float())
        w3 = w.unsqueeze(-1)
        denom = w3.sum() * float(self.cfg.n_mels) + 1e-8
        l1 = (diff.abs() * w3).sum() / denom
        mse = (diff.pow(2) * w3).sum() / denom
        return {"loss": 0.5 * l1 + 0.5 * mse, "l1_loss": l1.detach(), "mse_loss": mse.detach()}

    @torch.inference_mode()
    def sample_mel(
        self,
        *,
        roll_cond: torch.Tensor,  # [B, T, 268]
        inst_id: torch.Tensor,  # [B]
        ref_mel: torch.Tensor | None = None,
        ref_mask: torch.Tensor | None = None,
        mpe_cond: torch.Tensor | None = None,
        context_mel: torch.Tensor | None = None,
        frame_mask: torch.Tensor | None = None,
        steps: int = 20,
        guidance_scale: float = 2.0,
        seed: int | None = None,
    ) -> torch.Tensor:
        """Sample raw BigVGAN-v2 log-mel `[B, T, 128]` via Midpoint ODE integration (`t=1 -> 0`)."""
        B, T, _ = roll_cond.shape
        device = roll_cond.device
        dtype = self.out_proj.weight.dtype

        cond_h = self.encode_roll_cond(
            roll_cond,
            frame_mask=frame_mask,
            mpe_cond=mpe_cond,
            context_mel=context_mel,
        )
        ref_norm = self.normalize_mel(ref_mel) if ref_mel is not None else None
        t_vec, t_mem = self.encode_timbre(ref_norm, ref_mask, B, device, dtype)
        null_v = self.null_timbre_vec.to(device=device, dtype=dtype).expand(B, -1)
        null_m = self.null_timbre_mem.to(device=device, dtype=dtype).expand(B, -1, -1)
        null_inst = torch.full_like(inst_id, self.cfg.n_instruments)

        if seed is not None:
            gen = torch.Generator(device="cpu").manual_seed(int(seed))
            x = torch.randn((B, T, self.cfg.n_mels), generator=gen, dtype=torch.float32).to(device=device, dtype=dtype)
        else:
            x = torch.randn((B, T, self.cfg.n_mels), device=device, dtype=dtype)

        ts = torch.linspace(1.0, 0.0, steps + 1, device=device, dtype=dtype)

        def _vel(cur_x: torch.Tensor, cur_t: torch.Tensor) -> torch.Tensor:
            if abs(guidance_scale - 1.0) < 1e-4:
                return self.predict_velocity(cur_x, cur_t, cond_h, t_vec, t_mem, inst_id, frame_mask=frame_mask)
            v_c = self.predict_velocity(cur_x, cur_t, cond_h, t_vec, t_mem, inst_id, frame_mask=frame_mask)
            v_u = self.predict_velocity(cur_x, cur_t, cond_h, null_v, null_m, null_inst, frame_mask=frame_mask)
            return v_u + float(guidance_scale) * (v_c - v_u)

        for i in range(steps):
            t0 = ts[i].expand(B)
            t1 = ts[i + 1].expand(B)
            dt = t1[0] - t0[0]
            v0 = _vel(x, t0)
            v_mid = _vel(x + 0.5 * dt * v0, 0.5 * (t0 + t1))
            x = x + dt * v_mid

        return self.denormalize_mel(x)
