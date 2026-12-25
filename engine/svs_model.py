"""Lightweight ~78M Conditional Flow-Matching Finnish SVS + Zero-Shot Timbre (`engine/svs_model.py`).

Implements Spec 009 (`WRK-006`):
  - Pure PyTorch (`bf16`/`fp16`/`fp32`) running identically on CUDA, Intel Arc XPU, and CPU.
  - 14-layer hybrid ConvNeXt + RoPE Diffusion Transformer (`d_model=512`, `n_heads=8`, SwiGLU,
    bottlenecked AdaLN-Zero, interleaved 16-token Perceiver timbre cross-attention).
  - Built-in Zero-Shot Timbre Encoder (`ref_mel [B, T_ref, 128]` -> global `timbre_vec` + `16`-token
    `timbre_mem`), enabling both deterministic IPA+F0 SVS and zero-shot SVC from one model.
  - BigVGAN-v2 44.1 kHz / 128-mel compatible log-mel extractor (`extract_bigvgan_mel`).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F

from engine.svs_planner import (
    SVS_FMAX,
    SVS_FMIN,
    SVS_HOP_LENGTH,
    SVS_N_FFT,
    SVS_N_MELS,
    SVS_SAMPLE_RATE,
    SVS_WIN_SIZE,
)
from engine.training.alignment import FINNISH_IPA_TOKENS

# ---------------------------------------------------------------------------
# 1. Config
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FinnishSVSConfig:
    """Hyperparameters for `FinnishSVSModel` (`default_80m` ≈ 78M parameters)."""

    vocab_size: int = len(FINNISH_IPA_TOKENS)
    n_mels: int = SVS_N_MELS
    d_model: int = 512
    n_layers: int = 14
    n_heads: int = 8
    ffn_hidden: int = 1368
    adaln_bottleneck: int = 256
    conv_kernel: int = 7
    timbre_layers: int = 4
    timbre_tokens: int = 16
    cross_attn_every: int = 2
    dropout: float = 0.05
    mel_mean: float = -5.5
    mel_std: float = 2.5
    use_timbre_controls: bool = False

    @classmethod
    def default_80m(cls) -> "FinnishSVSConfig":
        return cls()

    @classmethod
    def tiny_test(cls) -> "FinnishSVSConfig":
        return cls(
            d_model=64,
            n_layers=2,
            n_heads=4,
            ffn_hidden=128,
            adaln_bottleneck=32,
            timbre_layers=2,
            timbre_tokens=4,
            dropout=0.0,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FinnishSVSConfig":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# ---------------------------------------------------------------------------
# 2. BigVGAN-v2 Compatible 44.1 kHz / 128-Band Slaney Log-Mel Extractor
# ---------------------------------------------------------------------------


def _hz_to_mel_slaney(freq_hz: float) -> float:
    f_sp = 200.0 / 3.0
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = math.log(6.4) / 27.0
    if freq_hz >= min_log_hz:
        return min_log_mel + math.log(freq_hz / min_log_hz) / logstep
    return freq_hz / f_sp


def _mel_to_hz_slaney(mel: float) -> float:
    f_sp = 200.0 / 3.0
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = math.log(6.4) / 27.0
    if mel >= min_log_mel:
        return min_log_hz * math.exp(logstep * (mel - min_log_mel))
    return f_sp * mel


def build_slaney_mel_basis(
    sr: int = SVS_SAMPLE_RATE,
    n_fft: int = SVS_N_FFT,
    n_mels: int = SVS_N_MELS,
    fmin: float = SVS_FMIN,
    fmax: float = SVS_FMAX,
) -> torch.Tensor:
    """Construct exact Slaney-normalized mel filterbank `[n_mels, n_fft // 2 + 1]` matching librosa/BigVGAN-v2."""
    n_freqs = n_fft // 2 + 1
    all_freqs = torch.linspace(0.0, float(sr) / 2.0, n_freqs, dtype=torch.float64)
    m_min = _hz_to_mel_slaney(fmin)
    m_max = _hz_to_mel_slaney(fmax)
    m_pts = torch.linspace(m_min, m_max, n_mels + 2, dtype=torch.float64)
    f_pts = torch.tensor([_mel_to_hz_slaney(float(m)) for m in m_pts], dtype=torch.float64)
    f_diff = f_pts[1:] - f_pts[:-1]

    ramps = f_pts.unsqueeze(1) - all_freqs.unsqueeze(0)  # [n_mels + 2, n_freqs]
    weights = torch.zeros((n_mels, n_freqs), dtype=torch.float64)
    for i in range(n_mels):
        lower = -ramps[i] / (f_diff[i] + 1e-12)
        upper = ramps[i + 2] / (f_diff[i + 1] + 1e-12)
        weights[i] = torch.clamp(torch.minimum(lower, upper), min=0.0)

    # Slaney area normalization: 2 / (f_{m+2} - f_m)
    enorm = 2.0 / (f_pts[2 : n_mels + 2] - f_pts[:n_mels] + 1e-12)
    weights *= enorm.unsqueeze(1)
    return weights.to(torch.float32)


def extract_bigvgan_mel(
    wav: torch.Tensor,
    *,
    mel_basis: torch.Tensor | None = None,
    hann_window: torch.Tensor | None = None,
    n_fft: int = SVS_N_FFT,
    win_size: int = SVS_WIN_SIZE,
    hop_length: int = SVS_HOP_LENGTH,
) -> torch.Tensor:
    """Compute BigVGAN-v2 compatible natural-log mel spectrogram `[B, T, n_mels]` from `[B, N]` 44.1 kHz audio."""
    if wav.ndim == 1:
        wav = wav.unsqueeze(0)
    x = wav.float()
    pad = (n_fft - hop_length) // 2
    x = F.pad(x.unsqueeze(1), (pad, pad), mode="reflect").squeeze(1)

    win = hann_window.to(device=x.device, dtype=torch.float32) if hann_window is not None else torch.hann_window(win_size, device=x.device, dtype=torch.float32)
    spec = torch.stft(
        x,
        n_fft=n_fft,
        hop_length=hop_length,
        win_length=win_size,
        window=win,
        center=False,
        pad_mode="reflect",
        normalized=False,
        onesided=True,
        return_complex=True,
    )
    mag = torch.sqrt(torch.clamp(spec.real.pow(2) + spec.imag.pow(2), min=1e-9))  # [B, F, T]
    fb = mel_basis.to(device=x.device, dtype=torch.float32) if mel_basis is not None else build_slaney_mel_basis().to(x.device)
    mel = torch.matmul(fb, mag)  # [B, n_mels, T]
    log_mel = torch.log(torch.clamp(mel, min=1e-5))
    return log_mel.transpose(1, 2).contiguous()  # [B, T, n_mels]


def extract_mel_timbre_controls(
    mel: torch.Tensor,
    uv_mask: torch.Tensor | None = None,
    *,
    smooth_frames: int = 5,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Extract physical `[0, 1]` `(loudness, effort, breathiness)` from BigVGAN-v2 128-mel `[B, T, 128]` (`SPEC-070`).

    Uses exact Slaney 44.1 kHz / 128-mel frequency bands:
      - `loudness`: vocal core bins `2..80` (`93–4,700 Hz`), absolute log-mel energy `[-9.5, -2.5] -> [0, 1]`
      - `effort`: gain-invariant Singer's Formant tilt `bins 46..84 (1.6–5.4 kHz) - bins 2..32 (93–1,020 Hz)`
      - `breathiness`: gain-invariant HF aspiration `bins 88..116 (6.1–15 kHz) - bins 28..68 (0.9–3.2 kHz)`,
        gated by `uv_mask` so unvoiced stops/fricatives (`s, h, t, k, p`) stay sharp.
    """
    m = mel.float()
    squeeze_b = False
    if m.ndim == 2:
        m = m.unsqueeze(0)
        squeeze_b = True

    core_db = m[..., 2:80].mean(dim=-1)
    loudness = ((core_db + 9.5) / 7.0).clamp(0.0, 1.0)

    low_body = m[..., 2:32].mean(dim=-1)
    singers_f = m[..., 46:84].mean(dim=-1)
    effort = (((singers_f - low_body) + 3.2) / 3.4).clamp(0.0, 1.0)

    mid_harm = m[..., 28:68].mean(dim=-1)
    hf_asp = m[..., 88:116].mean(dim=-1)
    breathiness = (((hf_asp - mid_harm) + 4.2) / 3.7).clamp(0.0, 1.0)

    if smooth_frames > 1 and m.shape[1] >= smooth_frames:
        k = int(smooth_frames) | 1
        pad = k // 2
        def _sm(x: torch.Tensor) -> torch.Tensor:
            return F.avg_pool1d(F.pad(x.unsqueeze(1), (pad, pad), mode="replicate"), kernel_size=k, stride=1).squeeze(1)
        loudness = _sm(loudness)
        effort = _sm(effort)
        breathiness = _sm(breathiness)

    if uv_mask is not None:
        uv = uv_mask.float()
        if uv.ndim == 1:
            uv = uv.unsqueeze(0)
        breathiness = breathiness * uv

    if squeeze_b:
        return loudness[0], effort[0], breathiness[0]
    return loudness, effort, breathiness


# ---------------------------------------------------------------------------
# 3. Core Building Blocks (RoPE, SwiGLU, ConvNeXt, Bottlenecked AdaLN-Zero)
# ---------------------------------------------------------------------------


def _apply_rope(x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor) -> torch.Tensor:
    """Apply rotary position embeddings to `x: [B, H, T, D_h]`."""
    d_half = x.shape[-1] // 2
    x1, x2 = x[..., :d_half], x[..., d_half:]
    return torch.cat([x1 * cos - x2 * sin, x2 * cos + x1 * sin], dim=-1)


def _build_rope_cache(seq_len: int, head_dim: int, device: torch.device, dtype: torch.dtype) -> tuple[torch.Tensor, torch.Tensor]:
    half = head_dim // 2
    inv_freq = 1.0 / (10000.0 ** (torch.arange(0, half, device=device, dtype=torch.float32) / float(half)))
    pos = torch.arange(seq_len, device=device, dtype=torch.float32)
    angles = torch.outer(pos, inv_freq)  # [T, half]
    cos = angles.cos().to(dtype).view(1, 1, seq_len, half)
    sin = angles.sin().to(dtype).view(1, 1, seq_len, half)
    return cos, sin


class SinusoidalTimestepEmbed(nn.Module):
    def __init__(self, dim: int) -> None:
        super().__init__()
        self.dim = dim
        self.mlp = nn.Sequential(
            nn.Linear(dim, dim),
            nn.SiLU(),
            nn.Linear(dim, dim),
        )

    def forward(self, t: torch.Tensor) -> torch.Tensor:
        half = self.dim // 2
        freqs = torch.exp(-math.log(10000.0) * torch.arange(half, device=t.device, dtype=torch.float32) / float(max(1, half - 1)))
        args = (t.float() * 1000.0).unsqueeze(-1) * freqs.unsqueeze(0)
        emb = torch.cat([args.cos(), args.sin()], dim=-1)
        if self.dim % 2 == 1:
            emb = F.pad(emb, (0, 1))
        return self.mlp(emb.to(self.mlp[0].weight.dtype))


class ConvNeXt1DBlock(nn.Module):
    """Lightweight depthwise-separable 1D ConvNeXt block for crisp local acoustic articulation."""

    def __init__(self, dim: int, kernel_size: int = 7, mult: int = 2) -> None:
        super().__init__()
        self.dwconv = nn.Conv1d(dim, dim, kernel_size=kernel_size, padding=kernel_size // 2, groups=dim)
        self.norm = nn.LayerNorm(dim, eps=1e-6)
        self.pw1 = nn.Linear(dim, dim * mult)
        self.pw2 = nn.Linear(dim * mult, dim)

    def forward(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        # x: [B, T, D]
        res = x
        h = self.dwconv(x.transpose(1, 2)).transpose(1, 2)
        h = self.pw2(F.gelu(self.pw1(self.norm(h))))
        out = res + h
        if mask is not None:
            out = out * mask.unsqueeze(-1).to(out.dtype)
        return out


class SwiGLU(nn.Module):
    def __init__(self, dim: int, hidden_dim: int, dropout: float = 0.0) -> None:
        super().__init__()
        self.w_gate_up = nn.Linear(dim, hidden_dim * 2)
        self.w_down = nn.Linear(hidden_dim, dim)
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        gate, up = self.w_gate_up(x).chunk(2, dim=-1)
        return self.w_down(self.drop(F.silu(gate) * up))


class MultiHeadCrossAttention(nn.Module):
    def __init__(self, dim: int, n_heads: int, dropout: float = 0.0) -> None:
        super().__init__()
        self.n_heads = n_heads
        self.head_dim = dim // n_heads
        self.q_proj = nn.Linear(dim, dim, bias=False)
        self.kv_proj = nn.Linear(dim, dim * 2, bias=False)
        self.o_proj = nn.Linear(dim, dim, bias=False)
        self.dropout = dropout

    def forward(self, x: torch.Tensor, mem: torch.Tensor) -> torch.Tensor:
        B, T, D = x.shape
        M = mem.shape[1]
        q = self.q_proj(x).view(B, T, self.n_heads, self.head_dim).transpose(1, 2)
        k, v = self.kv_proj(mem).chunk(2, dim=-1)
        k = k.view(B, M, self.n_heads, self.head_dim).transpose(1, 2)
        v = v.view(B, M, self.n_heads, self.head_dim).transpose(1, 2)
        out = F.scaled_dot_product_attention(q, k, v, dropout_p=self.dropout if self.training else 0.0)
        return self.o_proj(out.transpose(1, 2).contiguous().view(B, T, D))


class HybridDiTBlock(nn.Module):
    """RoPE Self-Attention + Local Depthwise Conv + SwiGLU FFN with bottlenecked AdaLN-Zero + optional Timbre Cross-Attn."""

    def __init__(self, cfg: FinnishSVSConfig, *, use_cross_attn: bool = False) -> None:
        super().__init__()
        self.n_heads = cfg.n_heads
        self.head_dim = cfg.d_model // cfg.n_heads
        self.dropout = cfg.dropout

        self.norm1 = nn.LayerNorm(cfg.d_model, elementwise_affine=False, eps=1e-6)
        self.qkv = nn.Linear(cfg.d_model, cfg.d_model * 3, bias=False)
        self.o_proj = nn.Linear(cfg.d_model, cfg.d_model, bias=False)

        # Compact local depthwise-separable branch (sharpens Finnish stops/geminates)
        self.local_dw = nn.Conv1d(cfg.d_model, cfg.d_model, kernel_size=cfg.conv_kernel, padding=cfg.conv_kernel // 2, groups=cfg.d_model)
        self.local_pw = nn.Linear(cfg.d_model, cfg.d_model)

        self.use_cross_attn = use_cross_attn
        if use_cross_attn:
            self.norm_x = nn.LayerNorm(cfg.d_model, eps=1e-6)
            self.cross_attn = MultiHeadCrossAttention(cfg.d_model, cfg.n_heads, dropout=cfg.dropout)

        self.norm2 = nn.LayerNorm(cfg.d_model, elementwise_affine=False, eps=1e-6)
        self.ffn = SwiGLU(cfg.d_model, cfg.ffn_hidden, dropout=cfg.dropout)

        # Bottlenecked AdaLN-Zero modulation (6 * d_model: shift1, scale1, gate1, shift2, scale2, gate2)
        self.adaln = nn.Sequential(
            nn.SiLU(),
            nn.Linear(cfg.d_model, cfg.adaln_bottleneck),
            nn.SiLU(),
            nn.Linear(cfg.adaln_bottleneck, 6 * cfg.d_model),
        )
        nn.init.zeros_(self.adaln[-1].weight)
        nn.init.zeros_(self.adaln[-1].bias)

    def forward(
        self,
        x: torch.Tensor,
        cond_vec: torch.Tensor,
        cos: torch.Tensor,
        sin: torch.Tensor,
        *,
        attn_mask: torch.Tensor | None = None,
        timbre_mem: torch.Tensor | None = None,
    ) -> torch.Tensor:
        B, T, D = x.shape
        shift1, scale1, gate1, shift2, scale2, gate2 = self.adaln(cond_vec).unsqueeze(1).chunk(6, dim=-1)

        # 1. Self-Attention + Local Conv
        h = self.norm1(x) * (1.0 + scale1) + shift1
        q, k, v = self.qkv(h).chunk(3, dim=-1)
        q = _apply_rope(q.view(B, T, self.n_heads, self.head_dim).transpose(1, 2), cos, sin)
        k = _apply_rope(k.view(B, T, self.n_heads, self.head_dim).transpose(1, 2), cos, sin)
        v = v.view(B, T, self.n_heads, self.head_dim).transpose(1, 2)

        sdpa_mask = None
        if attn_mask is not None:
            # Broadcast [B, 1, 1, T] boolean mask (True = keep)
            sdpa_mask = attn_mask.bool().view(B, 1, 1, T)
        attn_out = F.scaled_dot_product_attention(
            q,
            k,
            v,
            attn_mask=sdpa_mask,
            dropout_p=self.dropout if self.training else 0.0,
        )
        attn_out = self.o_proj(attn_out.transpose(1, 2).contiguous().view(B, T, D))
        local_out = self.local_pw(F.silu(self.local_dw(h.transpose(1, 2)).transpose(1, 2)))
        x = x + gate1 * (attn_out + local_out)

        # 2. Optional Cross-Attention to 16-token Timbre Memory
        if self.use_cross_attn and timbre_mem is not None:
            x = x + self.cross_attn(self.norm_x(x), timbre_mem)

        # 3. SwiGLU FFN
        h2 = self.norm2(x) * (1.0 + scale2) + shift2
        x = x + gate2 * self.ffn(h2)
        if attn_mask is not None:
            x = x * attn_mask.unsqueeze(-1).to(x.dtype)
        return x


# ---------------------------------------------------------------------------
# 4. Zero-Shot Reference Timbre Encoder (Global Vector + 16-Token Memory)
# ---------------------------------------------------------------------------


class ZeroShotTimbreEncoder(nn.Module):
    """Encodes a disjoint 2-6s reference mel `[B, T_ref, 128]` into `(global_vec [B, D], mem [B, K, D])`."""

    def __init__(self, cfg: FinnishSVSConfig) -> None:
        super().__init__()
        d = cfg.d_model
        self.in_proj = nn.Linear(cfg.n_mels, d)
        self.blocks = nn.ModuleList([ConvNeXt1DBlock(d, kernel_size=5, mult=2) for _ in range(cfg.timbre_layers)])
        self.norm = nn.LayerNorm(d, eps=1e-6)
        # Attentive statistics pooling for global timbre vector
        self.pool_attn = nn.Linear(d, 1)
        self.global_proj = nn.Sequential(nn.Linear(d * 2, d), nn.SiLU(), nn.Linear(d, d))
        # Learned K-token Perceiver resampler for fine vocal texture cross-attention
        self.queries = nn.Parameter(torch.randn(1, cfg.timbre_tokens, d) * 0.02)
        self.resampler = MultiHeadCrossAttention(d, cfg.n_heads, dropout=cfg.dropout)
        self.resampler_norm = nn.LayerNorm(d, eps=1e-6)

    def forward(self, ref_mel: torch.Tensor, ref_mask: torch.Tensor | None = None) -> tuple[torch.Tensor, torch.Tensor]:
        B, T_ref, _ = ref_mel.shape
        h = self.in_proj(ref_mel)
        for blk in self.blocks:
            h = blk(h, mask=ref_mask)
        h = self.norm(h)

        scores = self.pool_attn(h).squeeze(-1)  # [B, T_ref]
        if ref_mask is not None:
            scores = scores.masked_fill(~ref_mask.bool(), -1e4)
        w = torch.softmax(scores, dim=-1).unsqueeze(-1)  # [B, T_ref, 1]
        mean = (h * w).sum(dim=1)
        var = ((h - mean.unsqueeze(1)).pow(2) * w).sum(dim=1)
        std = torch.sqrt(torch.clamp(var, min=1e-5))
        global_vec = self.global_proj(torch.cat([mean, std], dim=-1))

        q = self.queries.expand(B, -1, -1)
        mem = self.resampler_norm(q + self.resampler(q, h))
        return global_vec, mem


# ---------------------------------------------------------------------------
# 5. Full Conditional Flow-Matching SVS Model
# ---------------------------------------------------------------------------


class FinnishSVSModel(nn.Module):
    """~78M Conditional Flow-Matching SVS + Zero-Shot Timbre model (Spec 009)."""

    def __init__(self, cfg: FinnishSVSConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or FinnishSVSConfig.default_80m()
        d = self.cfg.d_model

        self.register_buffer("mel_mean", torch.tensor(float(self.cfg.mel_mean), dtype=torch.float32))
        self.register_buffer("mel_std", torch.tensor(float(self.cfg.mel_std), dtype=torch.float32))

        # Frame-level linguistic + pitch + dynamics conditioning encoder
        self.ph_emb = nn.Embedding(self.cfg.vocab_size, d)
        self.cont_proj = nn.Linear(6, d)  # [rel_pos, log_dur, log2_f0_norm, uv_mask, energy, has_energy]
        self.timbre_ctrl_proj: nn.Linear | None = None
        if self.cfg.use_timbre_controls:
            # Zero-initialized residual `[effort*has_e, has_e, breath*has_b, has_b]` -> bit-exact v2 at step 0!
            self.timbre_ctrl_proj = nn.Linear(4, d)
            nn.init.zeros_(self.timbre_ctrl_proj.weight)
            nn.init.zeros_(self.timbre_ctrl_proj.bias)
        self.cond_convs = nn.ModuleList([ConvNeXt1DBlock(d, kernel_size=5, mult=2) for _ in range(3)])
        self.cond_norm = nn.LayerNorm(d, eps=1e-6)

        # Global conditioning: timestep + mode (0=speech, 1=singing) + zero-shot timbre
        self.time_emb = SinusoidalTimestepEmbed(d)
        self.mode_emb = nn.Embedding(2, d)
        self.timbre_encoder = ZeroShotTimbreEncoder(self.cfg)
        self.null_timbre_vec = nn.Parameter(torch.zeros(1, d))
        self.null_timbre_mem = nn.Parameter(torch.zeros(1, self.cfg.timbre_tokens, d))

        # DiT input fusion: concat([x_t_mel (128), cond_h (D)]) -> D
        self.x_in_proj = nn.Linear(self.cfg.n_mels + d, d)
        self.blocks = nn.ModuleList(
            [
                HybridDiTBlock(self.cfg, use_cross_attn=((i % self.cfg.cross_attn_every) == 1))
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

    def encode_frame_cond(
        self,
        ph_ids: torch.Tensor,
        ph_rel_pos: torch.Tensor,
        ph_log_dur: torch.Tensor,
        log2_f0_norm: torch.Tensor,
        uv_mask: torch.Tensor,
        energy: torch.Tensor,
        has_energy: torch.Tensor,
        frame_mask: torch.Tensor | None = None,
        effort: torch.Tensor | None = None,
        has_effort: torch.Tensor | None = None,
        breathiness: torch.Tensor | None = None,
        has_breathiness: torch.Tensor | None = None,
    ) -> torch.Tensor:
        w_dtype = self.ph_emb.weight.dtype
        cont = torch.stack(
            [ph_rel_pos, ph_log_dur, log2_f0_norm, uv_mask, energy * has_energy, has_energy],
            dim=-1,
        ).to(w_dtype)
        h = self.ph_emb(ph_ids) + self.cont_proj(cont)
        if self.timbre_ctrl_proj is not None:
            ef = effort if effort is not None else torch.zeros_like(energy)
            hef = has_effort if has_effort is not None else torch.zeros_like(has_energy)
            br = breathiness if breathiness is not None else torch.zeros_like(energy)
            hbr = has_breathiness if has_breathiness is not None else torch.zeros_like(has_energy)
            ctrl = torch.stack([ef * hef, hef, br * hbr, hbr], dim=-1).to(w_dtype)
            h = h + self.timbre_ctrl_proj(ctrl)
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
        mode_id: torch.Tensor,
        frame_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        B, T, _ = x_t.shape
        x = self.x_in_proj(torch.cat([x_t, cond_h], dim=-1))
        cond_vec = self.time_emb(t) + self.mode_emb(mode_id) + timbre_vec
        cos, sin = _build_rope_cache(T, self.cfg.d_model // self.cfg.n_heads, x.device, x.dtype)

        for blk in self.blocks:
            x = blk(x, cond_vec, cos, sin, attn_mask=frame_mask, timbre_mem=timbre_mem)

        shift_f, scale_f = self.final_adaln(cond_vec).unsqueeze(1).chunk(2, dim=-1)
        x = self.final_norm(x) * (1.0 + scale_f) + shift_f
        return self.out_proj(x)

    def compute_cfm_loss(
        self,
        *,
        target_mel: torch.Tensor,  # [B, T, 128] raw BigVGAN log-mel
        ph_ids: torch.Tensor,
        ph_rel_pos: torch.Tensor,
        ph_log_dur: torch.Tensor,
        log2_f0_norm: torch.Tensor,
        uv_mask: torch.Tensor,
        energy: torch.Tensor,
        mode_id: torch.Tensor,  # [B] int64 (0=speech, 1=singing)
        frame_mask: torch.Tensor,  # [B, T] float/bool (1=valid)
        loss_mask: torch.Tensor | None = None,  # [B, T] optional mask (0 on foreign <unk> frames)
        ref_mel: torch.Tensor | None = None,
        ref_mask: torch.Tensor | None = None,
        effort: torch.Tensor | None = None,
        breathiness: torch.Tensor | None = None,
        cfg_drop_prob: float = 0.15,
        energy_drop_prob: float = 0.30,
        timbre_ctrl_drop_prob: float = 0.20,
        voiced_weight: float = 1.4,
    ) -> dict[str, torch.Tensor]:
        """Compute OT-CFM masked hybrid L1+MSE velocity loss with logit-normal timesteps and CFG dropout."""
        B, T, _ = target_mel.shape
        device, dtype = target_mel.device, target_mel.dtype

        x0 = self.normalize_mel(target_mel)
        x1 = torch.randn_like(x0)
        # Logit-normal timestep sampling (focuses capacity on mid-trajectory articulation & timbre)
        t = torch.sigmoid(torch.randn((B,), device=device, dtype=torch.float32)).clamp(1e-4, 1.0 - 1e-4).to(dtype)
        t_view = t.view(B, 1, 1)
        x_t = (1.0 - t_view) * x0 + t_view * x1
        target_v = x1 - x0

        # Random independent conditioning dropout so inference works with any subset (or none!)
        if self.training and energy_drop_prob > 0.0:
            keep_e = (torch.rand((B, 1), device=device) >= energy_drop_prob).to(dtype)
        else:
            keep_e = torch.ones((B, 1), device=device, dtype=dtype)
        has_energy = keep_e.expand(B, T)

        eff_t, heff_t, br_t, hbr_t = None, None, None, None
        if self.timbre_ctrl_proj is not None:
            if effort is None or breathiness is None:
                mel_l, mel_e, mel_b = extract_mel_timbre_controls(target_mel, uv_mask)
                if effort is None:
                    effort = mel_e.to(dtype)
                if breathiness is None:
                    breathiness = mel_b.to(dtype)
                _ = mel_l
            eff_t = effort.to(dtype)
            br_t = breathiness.to(dtype)
            if self.training and timbre_ctrl_drop_prob > 0.0:
                joint_keep = (torch.rand((B, 1), device=device) >= 0.15).to(dtype)
                keep_ef = (torch.rand((B, 1), device=device) >= timbre_ctrl_drop_prob).to(dtype) * joint_keep
                keep_br = (torch.rand((B, 1), device=device) >= timbre_ctrl_drop_prob).to(dtype) * joint_keep
                has_energy = has_energy * joint_keep.expand(B, T)
            else:
                keep_ef = torch.ones((B, 1), device=device, dtype=dtype)
                keep_br = torch.ones((B, 1), device=device, dtype=dtype)
            heff_t = keep_ef.expand(B, T)
            hbr_t = keep_br.expand(B, T)

        cond_h = self.encode_frame_cond(
            ph_ids,
            ph_rel_pos,
            ph_log_dur,
            log2_f0_norm,
            uv_mask,
            energy,
            has_energy,
            frame_mask=frame_mask,
            effort=eff_t,
            has_effort=heff_t,
            breathiness=br_t,
            has_breathiness=hbr_t,
        )

        ref_norm = self.normalize_mel(ref_mel) if ref_mel is not None else None
        timbre_vec, timbre_mem = self.encode_timbre(ref_norm, ref_mask, B, device, dtype)

        # Replace missing-ref items (ref_mask all zeros) or CFG-dropped items with learned null timbre
        null_v = self.null_timbre_vec.to(device=device, dtype=dtype).expand(B, -1)
        null_m = self.null_timbre_mem.to(device=device, dtype=dtype).expand(B, -1, -1)
        drop_t = torch.zeros((B,), device=device, dtype=torch.bool)
        if ref_mask is not None:
            drop_t = drop_t | (ref_mask.sum(dim=1) <= 0.5)
        if self.training and cfg_drop_prob > 0.0:
            drop_t = drop_t | (torch.rand((B,), device=device) < cfg_drop_prob)
        if drop_t.any():
            timbre_vec = torch.where(drop_t.view(B, 1), null_v, timbre_vec)
            timbre_mem = torch.where(drop_t.view(B, 1, 1), null_m, timbre_mem)

        pred_v = self.predict_velocity(x_t, t, cond_h, timbre_vec, timbre_mem, mode_id, frame_mask=frame_mask)

        diff = pred_v.float() - target_v.float()
        w = frame_mask.float() * (1.0 + (voiced_weight - 1.0) * uv_mask.float())
        if loss_mask is not None:
            w = w * loss_mask.float()
        w3 = w.unsqueeze(-1)
        denom = w3.sum() * float(self.cfg.n_mels) + 1e-8
        l1_loss = (diff.abs() * w3).sum() / denom
        mse_loss = (diff.pow(2) * w3).sum() / denom
        loss = 0.5 * l1_loss + 0.5 * mse_loss
        return {"loss": loss, "l1_loss": l1_loss.detach(), "mse_loss": mse_loss.detach()}

    @torch.inference_mode()
    def sample_mel(
        self,
        *,
        ph_ids: torch.Tensor,
        ph_rel_pos: torch.Tensor,
        ph_log_dur: torch.Tensor,
        log2_f0_norm: torch.Tensor,
        uv_mask: torch.Tensor,
        energy: torch.Tensor | None = None,
        effort: torch.Tensor | None = None,
        breathiness: torch.Tensor | None = None,
        mode_id: torch.Tensor | None = None,
        ref_mel: torch.Tensor | None = None,
        ref_mask: torch.Tensor | None = None,
        frame_mask: torch.Tensor | None = None,
        steps: int = 16,
        guidance_scale: float = 2.0,
        solver: str = "midpoint",
        seed: int | None = None,
    ) -> torch.Tensor:
        """Sample raw BigVGAN-v2 log-mel `[B, T, 128]` via ODE integration from `t=1` (noise) -> `t=0` (mel)."""
        B, T = ph_ids.shape
        device = ph_ids.device
        dtype = self.out_proj.weight.dtype

        uv_f = uv_mask.to(dtype)
        if mode_id is None:
            mode_id = torch.ones((B,), device=device, dtype=torch.long)  # default: singing
        if energy is None:
            energy = torch.zeros((B, T), device=device, dtype=dtype)
            has_energy = torch.zeros((B, T), device=device, dtype=dtype)
        else:
            energy = energy.to(dtype)
            has_energy = torch.ones((B, T), device=device, dtype=dtype)

        eff_t = effort.to(dtype) if effort is not None else torch.zeros((B, T), device=device, dtype=dtype)
        heff_t = torch.ones((B, T), device=device, dtype=dtype) if effort is not None else torch.zeros((B, T), device=device, dtype=dtype)
        br_t = (breathiness.to(dtype) * uv_f) if breathiness is not None else torch.zeros((B, T), device=device, dtype=dtype)
        hbr_t = torch.ones((B, T), device=device, dtype=dtype) if breathiness is not None else torch.zeros((B, T), device=device, dtype=dtype)

        cond_h = self.encode_frame_cond(
            ph_ids,
            ph_rel_pos,
            ph_log_dur,
            log2_f0_norm,
            uv_mask,
            energy.to(dtype),
            has_energy,
            frame_mask=frame_mask,
            effort=eff_t,
            has_effort=heff_t,
            breathiness=br_t,
            has_breathiness=hbr_t,
        )

        ref_norm = self.normalize_mel(ref_mel) if ref_mel is not None else None
        timbre_vec, timbre_mem = self.encode_timbre(ref_norm, ref_mask, B, device, dtype)
        null_vec = self.null_timbre_vec.to(device=device, dtype=dtype).expand(B, -1)
        null_mem = self.null_timbre_mem.to(device=device, dtype=dtype).expand(B, -1, -1)

        gen = torch.Generator(device=device)
        if seed is not None:
            gen.manual_seed(int(seed))
        x = torch.randn((B, T, self.cfg.n_mels), generator=gen, device=device, dtype=dtype)

        use_cfg = ref_mel is not None and abs(float(guidance_scale) - 1.0) > 1e-4

        def _vel(x_cur: torch.Tensor, t_scalar: float) -> torch.Tensor:
            t_vec = torch.full((B,), t_scalar, device=device, dtype=dtype)
            if use_cfg:
                v_c = self.predict_velocity(x_cur, t_vec, cond_h, timbre_vec, timbre_mem, mode_id, frame_mask=frame_mask)
                v_u = self.predict_velocity(x_cur, t_vec, cond_h, null_vec, null_mem, mode_id, frame_mask=frame_mask)
                return v_u + float(guidance_scale) * (v_c - v_u)
            return self.predict_velocity(x_cur, t_vec, cond_h, timbre_vec, timbre_mem, mode_id, frame_mask=frame_mask)

        # Cosine-spaced time grid concentrates steps near fine acoustic detail (`t -> 0`)
        lin = torch.linspace(1.0, 0.0, max(2, int(steps) + 1))
        ts = [float(0.5 * (1.0 - math.cos(math.pi * float(u)))) for u in lin]

        for i in range(len(ts) - 1):
            t_cur, t_nxt = ts[i], ts[i + 1]
            dt = t_nxt - t_cur  # negative (integrating from 1 -> 0)
            v1 = _vel(x, t_cur)
            if solver == "midpoint" and i < len(ts) - 2:
                x_mid = x + 0.5 * dt * v1
                v_mid = _vel(x_mid, 0.5 * (t_cur + t_nxt))
                x = x + dt * v_mid
            else:
                x = x + dt * v1

        return self.denormalize_mel(x).float()
