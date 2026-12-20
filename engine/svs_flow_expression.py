"""Flow-Matching Singing F0 + Phoneme-Duration Expression Predictors (`engine/svs_flow_expression.py`).

Implements Spec 010 Seam C (`WRK-006` v2):
  - `FlowF0ExpressionPredictor` (~3.9M params, 6-layer ConvNeXt+RoPE DiT at 86.13 Hz):
      Predicts continuous 2-channel human singing micro-prosody `[f0_residual_st / 2.0, voiced_soft * 2 - 1]`
      via Optimal-Transport Conditional Flow Matching (OT-CFM) + 1st-order temporal smoothness loss.
      Unlike L1 regression (which collapses opposite vibrato phases to 0 cents / flat pitch), OT-CFM
      samples coherent 5-7 Hz vibrato, organic onset pitch scoops, legato portamento glides, and
      expressive phrase-end breath drops!
  - `FlowDurationPredictor` (~1.0M params, 4-layer ConvNeXt+RoPE DiT at phoneme level):
      Predicts per-phoneme log-duration residuals (`[-0.65, +0.65]`) to give MIDI phrases human rubato
      and consonant/vowel articulation balance, strictly beat-locked per note (`apply_beat_locked_durations`)
      so multi-track DAW arrangements never drift off the grid (`POS-03`).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from engine.svs_model import (
    ConvNeXt1DBlock,
    FinnishSVSConfig,
    HybridDiTBlock,
    SinusoidalTimestepEmbed,
    _build_rope_cache,
)
from engine.training.alignment import FINNISH_IPA_TOKENS, FINNISH_IPA_VOCAB, SIL_TOKEN
from engine.training.gtsinger_prep import SCORE_COND_DIM

# ---------------------------------------------------------------------------
# 1. Configs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlowF0Config:
    """Hyperparameters for `FlowF0ExpressionPredictor` (~3.9M parameters)."""

    vocab_size: int = len(FINNISH_IPA_TOKENS)
    score_cond_dim: int = SCORE_COND_DIM
    d_model: int = 256
    n_layers: int = 6
    n_heads: int = 4
    ffn_hidden: int = 684
    adaln_bottleneck: int = 128
    conv_kernel: int = 7
    dropout: float = 0.05
    f0_scale_st: float = 2.0
    max_delta_st: float = 2.2
    deriv_loss_weight: float = 0.15

    @classmethod
    def default(cls) -> "FlowF0Config":
        return cls()

    @classmethod
    def tiny_test(cls) -> "FlowF0Config":
        return cls(d_model=64, n_layers=2, n_heads=4, ffn_hidden=128, adaln_bottleneck=32, dropout=0.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FlowF0Config":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


DUR_FEAT_DIM = 9


@dataclass(frozen=True)
class FlowDurationConfig:
    """Hyperparameters for `FlowDurationPredictor` (~1.0M parameters)."""

    vocab_size: int = len(FINNISH_IPA_TOKENS)
    feat_dim: int = DUR_FEAT_DIM
    d_model: int = 160
    n_layers: int = 4
    n_heads: int = 4
    ffn_hidden: int = 428
    adaln_bottleneck: int = 96
    conv_kernel: int = 5
    dropout: float = 0.05
    max_log_ratio: float = 0.65

    @classmethod
    def default(cls) -> "FlowDurationConfig":
        return cls()

    @classmethod
    def tiny_test(cls) -> "FlowDurationConfig":
        return cls(d_model=48, n_layers=2, n_heads=4, ffn_hidden=96, adaln_bottleneck=24, dropout=0.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FlowDurationConfig":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


def _to_dit_cfg(d_model: int, n_heads: int, ffn_hidden: int, adaln_bottleneck: int, conv_kernel: int, dropout: float) -> FinnishSVSConfig:
    return FinnishSVSConfig(
        d_model=d_model,
        n_layers=1,
        n_heads=n_heads,
        ffn_hidden=ffn_hidden,
        adaln_bottleneck=adaln_bottleneck,
        conv_kernel=conv_kernel,
        dropout=dropout,
    )


# ---------------------------------------------------------------------------
# 2. Flow-Matching F0 + Voicedness Predictor (~3.9M params)
# ---------------------------------------------------------------------------


class FlowF0ExpressionPredictor(nn.Module):
    """OT-CFM generator for continuous singing F0 residual + soft voicedness `[B, T, 2]`."""

    def __init__(self, cfg: FlowF0Config | None = None) -> None:
        super().__init__()
        self.cfg = cfg or FlowF0Config()
        d = self.cfg.d_model

        self.ph_emb = nn.Embedding(self.cfg.vocab_size, d)
        self.cond_proj = nn.Linear(self.cfg.score_cond_dim, d)
        self.cond_convs = nn.ModuleList([ConvNeXt1DBlock(d, kernel_size=self.cfg.conv_kernel, mult=2) for _ in range(2)])
        self.cond_norm = nn.LayerNorm(d, eps=1e-6)
        self.null_cond = nn.Parameter(torch.zeros(1, 1, d))

        self.time_emb = SinusoidalTimestepEmbed(d)
        self.x_in_proj = nn.Linear(2 + d, d)
        dit_cfg = _to_dit_cfg(d, self.cfg.n_heads, self.cfg.ffn_hidden, self.cfg.adaln_bottleneck, self.cfg.conv_kernel, self.cfg.dropout)
        self.blocks = nn.ModuleList([HybridDiTBlock(dit_cfg, use_cross_attn=False) for _ in range(self.cfg.n_layers)])
        self.final_norm = nn.LayerNorm(d, elementwise_affine=False, eps=1e-6)
        self.final_adaln = nn.Sequential(nn.SiLU(), nn.Linear(d, 2 * d))
        nn.init.zeros_(self.final_adaln[-1].weight)
        nn.init.zeros_(self.final_adaln[-1].bias)
        self.out_proj = nn.Linear(d, 2)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def encode_cond(
        self,
        ph_ids: torch.Tensor,  # [B, T] int64
        score_cond: torch.Tensor,  # [B, T, 9] float
        frame_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        h = self.ph_emb(ph_ids) + self.cond_proj(score_cond.to(self.ph_emb.weight.dtype))
        for blk in self.cond_convs:
            h = blk(h, mask=frame_mask)
        return self.cond_norm(h)

    def predict_velocity(
        self,
        x_t: torch.Tensor,  # [B, T, 2]
        t: torch.Tensor,  # [B]
        cond_h: torch.Tensor,  # [B, T, D]
        frame_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        B, T, _ = x_t.shape
        x = self.x_in_proj(torch.cat([x_t, cond_h], dim=-1))
        cond_vec = self.time_emb(t)
        cos, sin = _build_rope_cache(T, self.cfg.d_model // self.cfg.n_heads, x.device, x.dtype)
        for blk in self.blocks:
            x = blk(x, cond_vec, cos, sin, attn_mask=frame_mask)
        shift_f, scale_f = self.final_adaln(cond_vec).unsqueeze(1).chunk(2, dim=-1)
        x = self.final_norm(x) * (1.0 + scale_f) + shift_f
        return self.out_proj(x)

    def compute_cfm_loss(
        self,
        *,
        target_f0_res_st: torch.Tensor,  # [B, T] semitone residual (0 on unvoiced)
        target_uv: torch.Tensor,  # [B, T] 0/1 voicedness
        ph_ids: torch.Tensor,  # [B, T]
        score_cond: torch.Tensor,  # [B, T, 9]
        frame_mask: torch.Tensor,  # [B, T]
        cfg_drop_prob: float = 0.15,
    ) -> dict[str, torch.Tensor]:
        B, T = ph_ids.shape
        device = ph_ids.device
        dtype = self.out_proj.weight.dtype

        ch0 = (target_f0_res_st.float().clamp(-3.0, 3.0) / float(self.cfg.f0_scale_st)).to(dtype)
        ch1 = (target_uv.float() * 2.0 - 1.0).to(dtype)
        x0 = torch.stack([ch0, ch1], dim=-1)  # [B, T, 2]
        x1 = torch.randn_like(x0)

        t = torch.sigmoid(torch.randn((B,), device=device, dtype=torch.float32)).clamp(1e-4, 1.0 - 1e-4).to(dtype)
        t_view = t.view(B, 1, 1)
        x_t = (1.0 - t_view) * x0 + t_view * x1
        target_v = x1 - x0

        cond_h = self.encode_cond(ph_ids, score_cond, frame_mask=frame_mask)
        if self.training and cfg_drop_prob > 0.0:
            drop = (torch.rand((B,), device=device) < cfg_drop_prob).view(B, 1, 1)
            cond_h = torch.where(drop, self.null_cond.to(device=device, dtype=dtype).expand(B, T, -1), cond_h)

        pred_v = self.predict_velocity(x_t, t, cond_h, frame_mask=frame_mask)
        diff = pred_v.float() - target_v.float()

        # Weight voiced frames higher on channel 0 (F0 residual), all valid frames equally on channel 1 (VUV)
        m = frame_mask.float()
        w0 = m * (0.25 + 1.75 * target_uv.float())
        w1 = m
        l1_0 = (diff[..., 0].abs() * w0).sum() / (w0.sum() + 1e-8)
        mse_0 = (diff[..., 0].pow(2) * w0).sum() / (w0.sum() + 1e-8)
        l1_1 = (diff[..., 1].abs() * w1).sum() / (w1.sum() + 1e-8)
        mse_1 = (diff[..., 1].pow(2) * w1).sum() / (w1.sum() + 1e-8)

        # 1st-order temporal derivative loss on F0 residual prevents frame-to-frame pitch jitter
        if T > 1:
            pred_x0_0 = x_t[..., 0].float() - t.view(B, 1).float() * pred_v[..., 0].float()
            d_pred = pred_x0_0[:, 1:] - pred_x0_0[:, :-1]
            d_tgt = ch0.float()[:, 1:] - ch0.float()[:, :-1]
            dm = m[:, 1:] * m[:, :-1] * target_uv.float()[:, 1:] * target_uv.float()[:, :-1]
            deriv_loss = ((d_pred - d_tgt).abs() * dm).sum() / (dm.sum() + 1e-8)
        else:
            deriv_loss = torch.zeros((), device=device)

        f0_loss = 0.5 * l1_0 + 0.5 * mse_0
        uv_loss = 0.5 * l1_1 + 0.5 * mse_1
        loss = f0_loss + 0.35 * uv_loss + float(self.cfg.deriv_loss_weight) * deriv_loss
        return {
            "loss": loss,
            "f0_loss": f0_loss.detach(),
            "uv_loss": uv_loss.detach(),
            "deriv_loss": deriv_loss.detach(),
        }

    @torch.inference_mode()
    def sample_expression(
        self,
        *,
        ph_ids: torch.Tensor,  # [B, T]
        score_cond: torch.Tensor,  # [B, T, 9]
        frame_mask: torch.Tensor | None = None,
        steps: int = 16,
        cfg_scale: float = 1.5,
        seed: int | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Sample `(f0_residual_st [B, T], voiced_prob [B, T])` via Midpoint ODE integration (`t=1 -> 0`)."""
        B, T = ph_ids.shape
        device = ph_ids.device
        dtype = self.out_proj.weight.dtype
        if frame_mask is None:
            frame_mask = torch.ones((B, T), device=device, dtype=torch.float32)

        cond_h = self.encode_cond(ph_ids, score_cond, frame_mask=frame_mask)
        null_h = self.null_cond.to(device=device, dtype=dtype).expand(B, T, -1)

        if seed is not None:
            gen = torch.Generator(device="cpu").manual_seed(int(seed))
            x = torch.randn((B, T, 2), generator=gen, dtype=torch.float32).to(device=device, dtype=dtype)
        else:
            x = torch.randn((B, T, 2), device=device, dtype=dtype)

        ts = torch.linspace(1.0, 0.0, steps + 1, device=device, dtype=dtype)

        def _vel(cur_x: torch.Tensor, cur_t: torch.Tensor) -> torch.Tensor:
            if abs(cfg_scale - 1.0) < 1e-4:
                return self.predict_velocity(cur_x, cur_t, cond_h, frame_mask=frame_mask)
            v_c = self.predict_velocity(cur_x, cur_t, cond_h, frame_mask=frame_mask)
            v_u = self.predict_velocity(cur_x, cur_t, null_h, frame_mask=frame_mask)
            return v_u + float(cfg_scale) * (v_c - v_u)

        for i in range(steps):
            t0 = ts[i].expand(B)
            t1 = ts[i + 1].expand(B)
            dt = t1[0] - t0[0]  # negative
            v0 = _vel(x, t0)
            t_mid = (0.5 * (t0 + t1))
            x_mid = x + 0.5 * dt * v0
            v_mid = _vel(x_mid, t_mid)
            x = x + dt * v_mid

        # Safety clamp (`NEG-02`): keep pitch within [-max_delta_st, +max_delta_st] & zero on silence/rest
        f0_res_st = (x[..., 0].float() * float(self.cfg.f0_scale_st)).clamp(
            -float(self.cfg.max_delta_st), float(self.cfg.max_delta_st)
        )
        voiced_prob = ((x[..., 1].float() + 1.0) * 0.5).clamp(0.0, 1.0)

        active = (score_cond[..., 7].float() > 0.5) & (ph_ids != FINNISH_IPA_VOCAB[SIL_TOKEN])
        f0_res_st = torch.where(active, f0_res_st, torch.zeros_like(f0_res_st))
        voiced_prob = torch.where(active, voiced_prob, torch.zeros_like(voiced_prob))
        return f0_res_st, voiced_prob


# ---------------------------------------------------------------------------
# 3. Flow-Matching Phoneme-Duration Residual Predictor (~1.0M params)
# ---------------------------------------------------------------------------


class FlowDurationPredictor(nn.Module):
    """OT-CFM generator for per-phoneme log-duration residuals `[B, N]` (beat-locked at inference)."""

    def __init__(self, cfg: FlowDurationConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or FlowDurationConfig()
        d = self.cfg.d_model

        self.ph_emb = nn.Embedding(self.cfg.vocab_size, d)
        self.feat_proj = nn.Linear(self.cfg.feat_dim, d)
        self.cond_conv = ConvNeXt1DBlock(d, kernel_size=self.cfg.conv_kernel, mult=2)
        self.cond_norm = nn.LayerNorm(d, eps=1e-6)
        self.null_cond = nn.Parameter(torch.zeros(1, 1, d))

        self.time_emb = SinusoidalTimestepEmbed(d)
        self.x_in_proj = nn.Linear(1 + d, d)
        dit_cfg = _to_dit_cfg(d, self.cfg.n_heads, self.cfg.ffn_hidden, self.cfg.adaln_bottleneck, self.cfg.conv_kernel, self.cfg.dropout)
        self.blocks = nn.ModuleList([HybridDiTBlock(dit_cfg, use_cross_attn=False) for _ in range(self.cfg.n_layers)])
        self.final_norm = nn.LayerNorm(d, elementwise_affine=False, eps=1e-6)
        self.final_adaln = nn.Sequential(nn.SiLU(), nn.Linear(d, 2 * d))
        nn.init.zeros_(self.final_adaln[-1].weight)
        nn.init.zeros_(self.final_adaln[-1].bias)
        self.out_proj = nn.Linear(d, 1)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def encode_cond(
        self,
        ph_ids: torch.Tensor,  # [B, N]
        ph_feats: torch.Tensor,  # [B, N, 9]
        mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        h = self.ph_emb(ph_ids) + self.feat_proj(ph_feats.to(self.ph_emb.weight.dtype))
        h = self.cond_conv(h, mask=mask)
        return self.cond_norm(h)

    def predict_velocity(
        self,
        x_t: torch.Tensor,  # [B, N, 1]
        t: torch.Tensor,  # [B]
        cond_h: torch.Tensor,  # [B, N, D]
        mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        B, N, _ = x_t.shape
        x = self.x_in_proj(torch.cat([x_t, cond_h], dim=-1))
        cond_vec = self.time_emb(t)
        cos, sin = _build_rope_cache(N, self.cfg.d_model // self.cfg.n_heads, x.device, x.dtype)
        for blk in self.blocks:
            x = blk(x, cond_vec, cos, sin, attn_mask=mask)
        shift_f, scale_f = self.final_adaln(cond_vec).unsqueeze(1).chunk(2, dim=-1)
        x = self.final_norm(x) * (1.0 + scale_f) + shift_f
        return self.out_proj(x)

    def compute_cfm_loss(
        self,
        *,
        target_log_ratio: torch.Tensor,  # [B, N]
        ph_ids: torch.Tensor,  # [B, N]
        ph_feats: torch.Tensor,  # [B, N, 9]
        mask: torch.Tensor,  # [B, N]
        cfg_drop_prob: float = 0.15,
    ) -> dict[str, torch.Tensor]:
        B, N = ph_ids.shape
        device = ph_ids.device
        dtype = self.out_proj.weight.dtype

        x0 = target_log_ratio.float().clamp(-self.cfg.max_log_ratio, self.cfg.max_log_ratio).unsqueeze(-1).to(dtype)
        x1 = torch.randn_like(x0)
        t = torch.sigmoid(torch.randn((B,), device=device, dtype=torch.float32)).clamp(1e-4, 1.0 - 1e-4).to(dtype)
        x_t = (1.0 - t.view(B, 1, 1)) * x0 + t.view(B, 1, 1) * x1
        target_v = x1 - x0

        cond_h = self.encode_cond(ph_ids, ph_feats, mask=mask)
        if self.training and cfg_drop_prob > 0.0:
            drop = (torch.rand((B,), device=device) < cfg_drop_prob).view(B, 1, 1)
            cond_h = torch.where(drop, self.null_cond.to(device=device, dtype=dtype).expand(B, N, -1), cond_h)

        pred_v = self.predict_velocity(x_t, t, cond_h, mask=mask)
        diff = (pred_v.float() - target_v.float()).squeeze(-1)
        m = mask.float()
        denom = m.sum() + 1e-8
        l1 = (diff.abs() * m).sum() / denom
        mse = (diff.pow(2) * m).sum() / denom
        return {"loss": 0.5 * l1 + 0.5 * mse, "l1": l1.detach(), "mse": mse.detach()}

    @torch.inference_mode()
    def sample_log_ratios(
        self,
        *,
        ph_ids: torch.Tensor,  # [B, N]
        ph_feats: torch.Tensor,  # [B, N, 9]
        mask: torch.Tensor | None = None,
        steps: int = 12,
        cfg_scale: float = 1.3,
        seed: int | None = None,
    ) -> torch.Tensor:
        """Sample per-phoneme log-duration residuals `[B, N]` clamped to `[-max_log_ratio, +max_log_ratio]`."""
        B, N = ph_ids.shape
        device = ph_ids.device
        dtype = self.out_proj.weight.dtype
        if mask is None:
            mask = torch.ones((B, N), device=device, dtype=torch.float32)

        cond_h = self.encode_cond(ph_ids, ph_feats, mask=mask)
        null_h = self.null_cond.to(device=device, dtype=dtype).expand(B, N, -1)
        if seed is not None:
            gen = torch.Generator(device="cpu").manual_seed(int(seed))
            x = torch.randn((B, N, 1), generator=gen, dtype=torch.float32).to(device=device, dtype=dtype)
        else:
            x = torch.randn((B, N, 1), device=device, dtype=dtype)

        ts = torch.linspace(1.0, 0.0, steps + 1, device=device, dtype=dtype)
        for i in range(steps):
            t0 = ts[i].expand(B)
            t1 = ts[i + 1].expand(B)
            dt = t1[0] - t0[0]
            if abs(cfg_scale - 1.0) < 1e-4:
                v0 = self.predict_velocity(x, t0, cond_h, mask=mask)
                v_mid = self.predict_velocity(x + 0.5 * dt * v0, 0.5 * (t0 + t1), cond_h, mask=mask)
            else:
                v0 = self.predict_velocity(x, t0, null_h, mask=mask) + float(cfg_scale) * (
                    self.predict_velocity(x, t0, cond_h, mask=mask) - self.predict_velocity(x, t0, null_h, mask=mask)
                )
                xm = x + 0.5 * dt * v0
                tm = 0.5 * (t0 + t1)
                v_mid = self.predict_velocity(xm, tm, null_h, mask=mask) + float(cfg_scale) * (
                    self.predict_velocity(xm, tm, cond_h, mask=mask) - self.predict_velocity(xm, tm, null_h, mask=mask)
                )
            x = x + dt * v_mid
        return x.squeeze(-1).float().clamp(-float(self.cfg.max_log_ratio), float(self.cfg.max_log_ratio))


# ---------------------------------------------------------------------------
# 4. Beat-Lock Duration Adjustment Helper (POS-03)
# ---------------------------------------------------------------------------


def apply_beat_locked_durations(
    note_spans: Sequence[Mapping[str, Any]],
    log_ratios: Sequence[float],
    *,
    window_start_sec: float,
    window_end_sec: float,
    strength: float = 0.65,
    min_phoneme_sec: float = 0.025,
) -> list[dict[str, Any]]:
    """Scale phoneme durations inside a single MIDI note by `exp(strength * log_ratio)` while staying beat-locked (`POS-03`).

    Guarantees:
      - First phoneme starts at `window_start_sec`, last phoneme ends at `window_end_sec` (exact `< 1e-9` error).
      - Every phoneme retains at least `min_phoneme_sec` (scaled down proportionally only if total window is tiny).
      - Zero cumulative drift across bars in a multi-track DAW mix!
    """
    if not note_spans:
        return []
    total_dur = max(1e-4, float(window_end_sec) - float(window_start_sec))
    n = len(note_spans)
    s = max(0.0, min(1.0, float(strength)))

    raw_durs: list[float] = []
    for i, sp in enumerate(note_spans):
        base = max(1e-4, float(sp["end_sec"]) - float(sp["start_sec"]))
        lr = float(log_ratios[i]) if i < len(log_ratios) else 0.0
        lr = max(-0.65, min(0.65, lr))
        raw_durs.append(max(min_phoneme_sec, base * math.exp(s * lr)))

    scale = total_dur / max(1e-9, sum(raw_durs))
    adj_durs = [d * scale for d in raw_durs]

    out: list[dict[str, Any]] = []
    cursor = float(window_start_sec)
    for i, (sp, d) in enumerate(zip(note_spans, adj_durs)):
        end = float(window_end_sec) if i == n - 1 else cursor + d
        item = dict(sp)
        item["start_sec"] = cursor
        item["end_sec"] = end
        out.append(item)
        cursor = end
    return out
