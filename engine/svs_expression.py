"""Lightweight ~1.2M Learned Singing Pitch-Expression Predictor (`engine/svs_expression.py`).

Takes rigid MIDI note + phoneme frame plans from `engine/svs_planner.py` (`humanize=0.0`) and
predicts natural human Finnish singing pitch micro-prosody (`delta_semitones` in `[-1.5, +1.5]`):
onset scoops, portamento bends, natural vibrato, and phrase-end release contours learned directly
from our 1,129 aligned 48 kHz Finnish singing clips (`/vol/aligned/finnish_distill_stage5`).

Runs in `< 10 ms` on CPU/XPU/CUDA and drops cleanly into `engine/svs_worker.py` when
`expression_mode="learned"` (alongside `"humanize"` and `"strict"`).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F

from engine.svs_model import ConvNeXt1DBlock
from engine.training.alignment import FINNISH_IPA_TOKENS


@dataclass(frozen=True)
class PitchExpressionConfig:
    vocab_size: int = len(FINNISH_IPA_TOKENS)
    d_model: int = 192
    n_layers: int = 4
    kernel_size: int = 7
    max_delta_semitones: float = 1.5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PitchExpressionConfig":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class SingingExpressionPredictor(nn.Module):
    """~1.2M 1D ConvNeXt pitch-expression residual network (`[B, T] -> delta_semitones [B, T]`)."""

    def __init__(self, cfg: PitchExpressionConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or PitchExpressionConfig()
        d = self.cfg.d_model
        self.ph_emb = nn.Embedding(self.cfg.vocab_size, d)
        # Continuous inputs: [ph_rel_pos, ph_log_dur, note_log2_f0, uv_mask]
        self.cont_proj = nn.Linear(4, d)
        self.blocks = nn.ModuleList(
            [ConvNeXt1DBlock(d, kernel_size=self.cfg.kernel_size, mult=2) for _ in range(self.cfg.n_layers)]
        )
        self.norm = nn.LayerNorm(d, eps=1e-6)
        self.delta_head = nn.Linear(d, 1)
        # Initialize near zero so initial predictions match clean MIDI pitch
        nn.init.zeros_(self.delta_head.weight)
        nn.init.zeros_(self.delta_head.bias)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def forward(
        self,
        ph_ids: torch.Tensor,
        ph_rel_pos: torch.Tensor,
        ph_log_dur: torch.Tensor,
        note_log2_f0: torch.Tensor,
        uv_mask: torch.Tensor,
        frame_mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Predict per-frame pitch offset in semitones `[-max_delta, +max_delta]`."""
        cont = torch.stack([ph_rel_pos, ph_log_dur, note_log2_f0, uv_mask], dim=-1).to(self.ph_emb.weight.dtype)
        h = self.ph_emb(ph_ids) + self.cont_proj(cont)
        for blk in self.blocks:
            h = blk(h, mask=frame_mask)
        raw = self.delta_head(self.norm(h)).squeeze(-1)
        return torch.tanh(raw) * float(self.cfg.max_delta_semitones)

    @torch.inference_mode()
    def apply_to_log2_f0(
        self,
        *,
        ph_ids: torch.Tensor,
        ph_rel_pos: torch.Tensor,
        ph_log_dur: torch.Tensor,
        note_log2_f0: torch.Tensor,
        uv_mask: torch.Tensor,
        strength: float = 1.0,
    ) -> torch.Tensor:
        """Return expressive `log2_f0_norm = note_log2_f0 + (strength * delta_semitones / 12.0)` on voiced frames."""
        delta_semi = self.forward(ph_ids, ph_rel_pos, ph_log_dur, note_log2_f0, uv_mask)
        shifted = note_log2_f0 + (float(strength) * delta_semi / 12.0)
        return torch.where(uv_mask > 0.5, shifted, torch.zeros_like(shifted))
