"""~5.8M Rolling-Window Streaming MIDI-to-Score Transformer (`SPEC-071` / `WRK-012`).

Inverse of `WRK-011` (`GestureFlowModel`): takes raw free-time MIDI note event sequences
`[B, T, 14]` (from `core/score_transcribe.py::extract_note_event_features`) and jointly predicts:
  - `log_beat_dur`: local quarter-note beat duration `log(sec)` (rubato tempo tracker)
  - `subdiv_logits`: 12-class beat phase (`LCM(4, 3)` — exact straight 16ths AND triplets!)
  - `dur_logits`: 11-class canonical score duration
  - `voice_logits`: 3-class voice/hand separation (`0=RH/Lead`, `1=LH/Bass`, `2=Inner`)
  - `downbeat_logit`: bar downbeat probability
  - `phrase_break_logit`: musical phrase boundary probability

Uses bounded-lookahead sliding-window RoPE attention (`window=256`, `lookahead=8` notes)
so both real-time streaming MIDI listeners and offline `.mid` transcription share the exact
same ~5.8M model (`~11.6 MB` fp16, `< 15 ms` CPU inference per window).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F

from core.score_transcribe import (
    NOTE_FEATURE_DIM,
    SCORE_DUR_CLASSES,
    SCORE_SUBDIVS_PER_BEAT,
    SCORE_VOICE_NAMES,
)


@dataclass(frozen=True)
class MidiToScoreConfig:
    in_dim: int = NOTE_FEATURE_DIM
    d_model: int = 256
    n_layers: int = 8
    n_heads: int = 8
    ffn_mult: float = 2.5
    window_size: int = 256
    lookahead: int = 8
    n_subdivs: int = SCORE_SUBDIVS_PER_BEAT
    n_durs: int = len(SCORE_DUR_CLASSES)
    n_voices: int = len(SCORE_VOICE_NAMES)
    dropout: float = 0.08

    @classmethod
    def default_6m(cls) -> "MidiToScoreConfig":
        return cls()

    @classmethod
    def tiny_test(cls) -> "MidiToScoreConfig":
        return cls(d_model=64, n_layers=2, n_heads=4, ffn_mult=2.0, dropout=0.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "MidiToScoreConfig":
        valid = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


class _RMSNorm(nn.Module):
    def __init__(self, dim: int, eps: float = 1e-6) -> None:
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x * torch.rsqrt(x.pow(2).mean(dim=-1, keepdim=True) + self.eps) * self.weight


def _apply_rope(q: torch.Tensor, k: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    T = q.shape[2]
    D = q.shape[3]
    half = D // 2
    inv_freq = 1.0 / (10000.0 ** (torch.arange(0, half, device=q.device, dtype=torch.float32) / max(1, half)))
    pos = torch.arange(T, device=q.device, dtype=torch.float32)
    freqs = torch.outer(pos, inv_freq)
    cos = freqs.cos().to(q.dtype)[None, None, :, :]
    sin = freqs.sin().to(q.dtype)[None, None, :, :]

    def rot(x: torch.Tensor) -> torch.Tensor:
        x1, x2 = x[..., :half], x[..., half : half * 2]
        return torch.cat([x1 * cos - x2 * sin, x2 * cos + x1 * sin], dim=-1)

    return rot(q), rot(k)


class _StreamingScoreBlock(nn.Module):
    def __init__(self, cfg: MidiToScoreConfig) -> None:
        super().__init__()
        d = cfg.d_model
        self.n_heads = cfg.n_heads
        self.head_dim = d // cfg.n_heads
        self.norm1 = _RMSNorm(d)
        self.qkv = nn.Linear(d, d * 3, bias=False)
        self.proj = nn.Linear(d, d, bias=False)
        self.norm2 = _RMSNorm(d)
        hid = int(d * cfg.ffn_mult)
        self.w12 = nn.Linear(d, hid * 2, bias=False)
        self.w3 = nn.Linear(hid, d, bias=False)
        self.drop = nn.Dropout(cfg.dropout)

    def forward(self, x: torch.Tensor, attn_mask: torch.Tensor | None) -> torch.Tensor:
        B, T, D = x.shape
        h = self.norm1(x)
        qkv = self.qkv(h).view(B, T, 3, self.n_heads, self.head_dim)
        q, k, v = qkv.unbind(dim=2)
        q = q.transpose(1, 2)
        k = k.transpose(1, 2)
        v = v.transpose(1, 2)
        q, k = _apply_rope(q, k)
        out = F.scaled_dot_product_attention(
            q,
            k,
            v,
            attn_mask=attn_mask,
            dropout_p=self.drop.p if self.training else 0.0,
        )
        out = out.transpose(1, 2).contiguous().view(B, T, D)
        x = x + self.drop(self.proj(out))
        u, g = self.w12(self.norm2(x)).chunk(2, dim=-1)
        x = x + self.drop(self.w3(F.silu(u) * g))
        return x


class StreamingMidiToScoreModel(nn.Module):
    """~5.8M streaming rolling-window Transformer for free-time MIDI-to-Score transcription (`SPEC-071`)."""

    def __init__(self, cfg: MidiToScoreConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or MidiToScoreConfig.default_6m()
        d = self.cfg.d_model
        self.in_proj = nn.Sequential(
            nn.Linear(self.cfg.in_dim, d),
            nn.SiLU(),
            nn.Linear(d, d),
        )
        self.blocks = nn.ModuleList([_StreamingScoreBlock(self.cfg) for _ in range(self.cfg.n_layers)])
        self.out_norm = _RMSNorm(d)

        self.beat_dur_head = nn.Linear(d, 1)
        self.subdiv_head = nn.Linear(d, self.cfg.n_subdivs)
        self.dur_head = nn.Linear(d, self.cfg.n_durs)
        self.voice_head = nn.Linear(d, self.cfg.n_voices)
        self.downbeat_head = nn.Linear(d, 1)
        self.phrase_break_head = nn.Linear(d, 1)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def _build_streaming_mask(
        self,
        seq_len: int,
        device: torch.device,
        valid_mask: torch.Tensor | None = None,
        lookahead_override: int | None = None,
    ) -> torch.Tensor:
        """Build boolean allow-mask `[B, 1, T, T]` (`True` = attend) with bounded past window & streaming lookahead."""
        la = self.cfg.lookahead if lookahead_override is None else max(0, int(lookahead_override))
        win = self.cfg.window_size
        idx = torch.arange(seq_len, device=device)
        diff = idx.unsqueeze(0) - idx.unsqueeze(1)  # col - row
        allow = (diff <= la) & (diff >= -win)  # [T, T]
        if valid_mask is None:
            return allow.unsqueeze(0).unsqueeze(0)
        vm = valid_mask.bool()  # [B, T]
        # Never attend to pad keys, but keep self-diagonal True for padded queries to avoid NaN softmax!
        key_ok = vm.unsqueeze(1).unsqueeze(2)  # [B, 1, 1, T]
        eye = torch.eye(seq_len, device=device, dtype=torch.bool).unsqueeze(0).unsqueeze(0)
        return (allow.unsqueeze(0).unsqueeze(0) & key_ok) | eye

    def forward(
        self,
        feats: torch.Tensor,  # [B, T, 14]
        valid_mask: torch.Tensor | None = None,  # [B, T] bool/float
        lookahead_override: int | None = None,
    ) -> dict[str, torch.Tensor]:
        B, T, _ = feats.shape
        x = self.in_proj(feats)
        amask = self._build_streaming_mask(T, feats.device, valid_mask=valid_mask, lookahead_override=lookahead_override)
        for blk in self.blocks:
            x = blk(x, amask)
        h = self.out_norm(x)
        return {
            "log_beat_dur": self.beat_dur_head(h).squeeze(-1),       # [B, T]
            "subdiv_logits": self.subdiv_head(h),                    # [B, T, 12]
            "dur_logits": self.dur_head(h),                          # [B, T, 11]
            "voice_logits": self.voice_head(h),                      # [B, T, 3]
            "downbeat_logit": self.downbeat_head(h).squeeze(-1),     # [B, T]
            "phrase_break_logit": self.phrase_break_head(h).squeeze(-1),  # [B, T]
        }

    def compute_loss(
        self,
        feats: torch.Tensor,
        valid_mask: torch.Tensor,
        *,
        target_log_beat_dur: torch.Tensor,
        target_subdiv: torch.Tensor,
        target_dur: torch.Tensor,
        target_voice: torch.Tensor,
        target_downbeat: torch.Tensor,
        target_phrase_break: torch.Tensor,
        lookahead_override: int | None = None,
    ) -> dict[str, torch.Tensor]:
        out = self.forward(feats, valid_mask=valid_mask, lookahead_override=lookahead_override)
        vm = valid_mask.bool()
        vm_f = vm.float()
        denom = vm_f.sum().clamp(min=1.0)

        l_bd = (F.smooth_l1_loss(out["log_beat_dur"].float(), target_log_beat_dur.float(), reduction="none", beta=0.05) * vm_f).sum() / denom
        l_sd = F.cross_entropy(out["subdiv_logits"].float()[vm], target_subdiv.long()[vm])
        l_du = F.cross_entropy(out["dur_logits"].float()[vm], target_dur.long()[vm])
        l_vo = F.cross_entropy(out["voice_logits"].float()[vm], target_voice.long()[vm])
        # Positive class weights for rarer downbeats (~10-20%) and phrase breaks (~3-8%)
        l_db = (
            F.binary_cross_entropy_with_logits(
                out["downbeat_logit"].float(),
                target_downbeat.float(),
                pos_weight=torch.tensor(3.0, device=feats.device),
                reduction="none",
            )
            * vm_f
        ).sum() / denom
        l_pb = (
            F.binary_cross_entropy_with_logits(
                out["phrase_break_logit"].float(),
                target_phrase_break.float(),
                pos_weight=torch.tensor(6.0, device=feats.device),
                reduction="none",
            )
            * vm_f
        ).sum() / denom

        total = 4.0 * l_bd + 1.4 * l_sd + 1.0 * l_du + 1.0 * l_vo + 0.6 * l_db + 0.5 * l_pb
        return {
            "loss": total,
            "beat_dur_loss": l_bd.detach(),
            "subdiv_loss": l_sd.detach(),
            "dur_loss": l_du.detach(),
            "voice_loss": l_vo.detach(),
            "downbeat_loss": l_db.detach(),
            "phrase_break_loss": l_pb.detach(),
        }
