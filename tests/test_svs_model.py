"""Offline PyTorch tests for `engine/svs_model.py` (`specs/009-finnish-flow-matching-svs.md` POS-03 & POS-04)."""
from __future__ import annotations

import pytest

torch = pytest.importorskip("torch")

from engine.svs_model import FinnishSVSConfig, FinnishSVSModel, extract_bigvgan_mel
from engine.svs_planner import SVS_N_MELS, SVS_SAMPLE_RATE


def test_pos03_tiny_svs_forward_backward_and_ode_sampling() -> None:
    """Spec 009 POS-03: tiny-config OT-CFM forward/backward + 4-step midpoint CFG sampling on CPU."""
    torch.manual_seed(42)
    cfg = FinnishSVSConfig.tiny_test()
    model = FinnishSVSModel(cfg)

    B, T, T_ref = 2, 48, 32
    target_mel = torch.randn(B, T, SVS_N_MELS) * 2.0 - 5.5
    ref_mel = torch.randn(B, T_ref, SVS_N_MELS) * 2.0 - 5.5
    ph_ids = torch.randint(1, cfg.vocab_size, (B, T))
    ph_rel_pos = torch.rand(B, T)
    ph_log_dur = torch.full((B, T), -2.5)
    log2_f0_norm = torch.randn(B, T) * 0.4
    uv_mask = (torch.rand(B, T) > 0.25).float()
    energy = torch.rand(B, T) * 0.4
    mode_id = torch.tensor([0, 1], dtype=torch.long)
    frame_mask = torch.ones(B, T)
    frame_mask[1, 36:] = 0.0

    # Training forward + backward
    model.train()
    out = model.compute_cfm_loss(
        target_mel=target_mel,
        ph_ids=ph_ids,
        ph_rel_pos=ph_rel_pos,
        ph_log_dur=ph_log_dur,
        log2_f0_norm=log2_f0_norm,
        uv_mask=uv_mask,
        energy=energy,
        mode_id=mode_id,
        frame_mask=frame_mask,
        ref_mel=ref_mel,
    )
    loss = out["loss"]
    assert torch.isfinite(loss) and float(loss) > 0.0
    loss.backward()
    assert model.ph_emb.weight.grad is not None and float(model.ph_emb.weight.grad.abs().sum()) > 0.0
    assert model.timbre_encoder.in_proj.weight.grad is not None
    assert model.blocks[0].qkv.weight.grad is not None

    # Sampling (4-step midpoint with CFG)
    model.eval()
    sampled = model.sample_mel(
        ph_ids=ph_ids[:1],
        ph_rel_pos=ph_rel_pos[:1],
        ph_log_dur=ph_log_dur[:1],
        log2_f0_norm=log2_f0_norm[:1],
        uv_mask=uv_mask[:1],
        ref_mel=ref_mel[:1],
        steps=4,
        guidance_scale=2.0,
        solver="midpoint",
        seed=123,
    )
    assert sampled.shape == (1, T, SVS_N_MELS)
    assert torch.isfinite(sampled).all()

    # BigVGAN-v2 mel extractor sanity check on 1.0s 44.1 kHz sine wave
    t_ax = torch.linspace(0.0, 1.0, SVS_SAMPLE_RATE)
    wav = 0.3 * torch.sin(2.0 * 3.14159265 * 440.0 * t_ax).unsqueeze(0)
    mel = extract_bigvgan_mel(wav)
    assert mel.shape[0] == 1 and mel.shape[2] == SVS_N_MELS
    assert 84 <= mel.shape[1] <= 88
    assert torch.isfinite(mel).all()


def test_pos04_default_80m_parameter_budget() -> None:
    """Spec 009 POS-04: production config stays inside [65M, 90M] (~78M target)."""
    cfg = FinnishSVSConfig.default_80m()
    model = FinnishSVSModel(cfg)
    n_params = model.count_parameters()
    assert 65_000_000 <= n_params <= 90_000_000, f"Unexpected parameter count: {n_params:,}"
