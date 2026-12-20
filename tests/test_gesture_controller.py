"""Offline unit tests for `WRK-011` Neural Expressive Gesture Controller (`specs/012-neural-gesture-controller.md`)."""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np
import pytest

from engine.gesture_engine import GestureController
from engine.gesture_schema import (
    GESTURE_CHANNEL_NAMES,
    GESTURE_FORMAT_VERSION,
    GESTURE_N_CHANNELS,
    GESTURE_SCORE_DIM,
    GESTURE_STYLES,
    GestureStream,
    decode_gesture_targets,
    encode_gesture_targets,
    extract_physical_gestures,
    rasterize_score_100hz,
    resolve_gesture_style,
    simplify_curve_dp,
)


def test_score_rasterizer_pos_and_empty_neg() -> None:
    # Worked POS example from specs/012: 3 legato notes + trailing rest
    notes = [
        {"start_sec": 0.0, "end_sec": 1.0, "pitch": 69, "velocity": 0.85},  # A4
        {"start_sec": 1.0, "end_sec": 2.0, "pitch": 73, "velocity": 0.90},  # C#5 (+4 st)
        {"start_sec": 2.0, "end_sec": 3.5, "pitch": 76, "velocity": 0.95},  # E5 (+3 st)
    ]
    rs = rasterize_score_100hz(notes, duration_sec=4.0)
    assert rs.score_cond.shape == (400, GESTURE_SCORE_DIM)
    assert np.all(np.isfinite(rs.score_cond))
    # Active on 0..3.5s, inactive in trailing rest 3.5..4.0s
    assert float(rs.active_mask[50]) == 1.0
    assert float(rs.active_mask[380]) == 0.0
    # Nominal pitch holds continuously through rest (no 0 Hz drop)
    assert float(rs.nominal_midi[380]) == pytest.approx(76.0)
    # Upward +4 semitone interval encoded on second note
    assert float(rs.score_cond[150, 7]) == pytest.approx(4.0 / 12.0, abs=1e-3)

    # Worked NEG example: empty score produces finite zero active_mask & A4 default
    rs_empty = rasterize_score_100hz([], duration_sec=2.0)
    assert rs_empty.score_cond.shape == (200, GESTURE_SCORE_DIM)
    assert np.all(np.isfinite(rs_empty.score_cond))
    assert float(np.sum(rs_empty.active_mask)) == 0.0
    assert float(rs_empty.nominal_midi[100]) == pytest.approx(69.0)

    # Unknown style must raise ValueError explicitly
    with pytest.raises(ValueError, match="Unknown gesture style"):
        resolve_gesture_style("kazoo")


def test_encode_decode_roundtrip_and_clamping() -> None:
    raw = np.array(
        [
            [-350.0, 0.0, 0.25, 0.1, 0.9, 1.0],
            [45.0, 0.8, 0.75, 0.4, 0.0, 0.5],
            [250.0, 1.4, -0.2, 0.5, 0.2, 0.0],
        ],
        dtype=np.float32,
    )
    enc = encode_gesture_targets(raw)
    dec = decode_gesture_targets(enc)
    assert dec[0, 0] == pytest.approx(-200.0)
    assert dec[1, 0] == pytest.approx(45.0, abs=1e-3)
    assert dec[2, 0] == pytest.approx(200.0)
    assert np.all((dec[:, 1:] >= 0.0) & (dec[:, 1:] <= 1.0))


def test_physical_gesture_extractor_recovers_vibrato_swell_brightness_noise() -> None:
    """Synthesize known physical tones and verify the 100 Hz extractor recovers all 6 channels."""
    sr = 22050
    dur = 2.0
    t = np.arange(int(sr * dur), dtype=np.float64) / sr

    # 1. Pure A4 (440 Hz) with +50c 5.5 Hz vibrato and smooth half-sine swell
    vib_cents = 50.0 * np.sin(2.0 * np.pi * 5.5 * t)
    inst_hz = 440.0 * (2.0 ** (vib_cents / 1200.0))
    phase = 2.0 * np.pi * np.cumsum(inst_hz) / sr
    env = np.sin(np.pi * t / dur)
    pure_sine = (0.7 * env * np.sin(phase)).astype(np.float32)

    # 2. Bright sawtooth harmonic stack vs pure sine
    bright_saw = (
        0.5 * env * sum((1.0 / k) * np.sin(k * phase) for k in range(1, 10))
    ).astype(np.float32)

    # 3. Breathy/noisy tone (sine + white noise)
    rng = np.random.default_rng(7)
    noisy_tone = (0.35 * env * np.sin(phase) + 0.25 * env * rng.standard_normal(len(t))).astype(np.float32)

    rs = rasterize_score_100hz([{"start_sec": 0.0, "end_sec": dur, "pitch": 69, "velocity": 0.9}], dur)
    f0_gt = np.interp(np.linspace(0, dur, len(rs.nominal_midi)), t, inst_hz).astype(np.float32)

    c_sine, pv, inten = extract_physical_gestures(pure_sine, sr, rs.nominal_midi, rs.active_mask, f0_hz=f0_gt)
    c_saw, _, _ = extract_physical_gestures(bright_saw, sr, rs.nominal_midi, rs.active_mask, f0_hz=f0_gt)
    c_noise, _, _ = extract_physical_gestures(noisy_tone, sr, rs.nominal_midi, rs.active_mask, f0_hz=f0_gt)

    assert c_sine.shape == (200, GESTURE_N_CHANNELS)
    assert 0.3 < inten < 0.95
    # Vibrato recovery: mid-phrase std should be close to 50 / sqrt(2) = 35.4 cents
    assert float(np.std(c_sine[30:170, 0])) == pytest.approx(35.4, abs=4.0)
    # Swell recovery: amplitude peaks near middle (t=1.0s) > edges (t=0.05s)
    assert float(c_sine[100, 1]) > float(c_sine[5, 1]) + 0.4
    # Brightness separation: bright saw >> pure sine
    assert float(np.mean(c_saw[40:160, 2])) > float(np.mean(c_sine[40:160, 2])) + 0.25
    # Noisiness separation: noisy tone >> pure sine
    assert float(np.mean(c_noise[40:160, 3])) > float(np.mean(c_sine[40:160, 3])) + 0.20


def test_controller_fallback_and_all_export_formats(tmp_path: Path) -> None:
    notes = [
        {"start_beat": 0.0, "dur_beats": 2.0, "pitch": 69, "velocity": 96},
        {"start_beat": 2.0, "dur_beats": 2.0, "pitch": 73, "velocity": 104},
        {"start_beat": 4.0, "dur_beats": 3.0, "pitch": 76, "velocity": 110},
    ]
    ctrl = GestureController(checkpoint_path=tmp_path / "missing.pt")
    stream = ctrl.generate(notes, duration_sec=4.0, bpm=120.0, style="bowed_strings", intensity=0.7, seed=42)
    assert stream.num_frames == 400
    assert stream.source_model == "physics_fallback"
    assert np.all(stream.f0_hz > 100.0)

    # 1. JSON round-trip
    p_json = stream.save_json(tmp_path / "out.gesture.json")
    loaded = GestureStream.load_json(p_json)
    assert loaded.style == "bowed_strings"
    assert loaded.num_frames == 400
    assert np.allclose(loaded.curves, stream.curves, atol=1e-3)

    # 2. CSV export
    p_csv = stream.save_csv(tmp_path / "out.gesture.csv")
    rows = list(csv.reader(p_csv.read_text(encoding="utf-8").splitlines()))
    assert rows[0] == ["t_sec", "nominal_midi", "f0_hz", *GESTURE_CHANNEL_NAMES]
    assert len(rows) == 401

    # 3. NPZ export
    p_npz = stream.save_npz(tmp_path / "out.gesture.npz")
    z = np.load(p_npz)
    assert z["curves"].shape == (400, 6)

    # 4. Gestate List Envelope export
    p_ges = stream.save_gestate_envelopes(tmp_path / "out.gesture.ges", prefix="v")
    ges_txt = p_ges.read_text(encoding="utf-8")
    assert "vHz : List Envelope" in ges_txt
    assert "vAmp : List Envelope" in ges_txt
    assert "Step 0.000 " in ges_txt
    assert "Ramp " in ges_txt

    # 5. 6-ch CV WAV export (if soundfile installed)
    sf = pytest.importorskip("soundfile")
    p_wav = stream.save_cv_wav(tmp_path / "out.gesture.wav", sample_rate=100)
    wav_arr, wav_sr = sf.read(str(p_wav), dtype="float32")
    assert wav_sr == 100
    assert wav_arr.shape == (400, 6)


def test_gesture_flow_model_forward_backward_and_sampling(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    from engine.gesture_model import GestureFlowConfig, GestureFlowModel

    cfg = GestureFlowConfig(d_model=64, n_layers=2, n_heads=4)
    model = GestureFlowModel(cfg)
    assert model.count_parameters() > 50_000

    B, T = 2, 64
    x1 = torch.randn(B, T, 6) * 0.5
    sc = torch.randn(B, T, 12)
    st = torch.tensor([0, 1], dtype=torch.long)
    inten = torch.tensor([0.5, 0.8], dtype=torch.float32)
    pv = torch.ones(B, T)
    pm = torch.ones(B, T, dtype=torch.bool)

    loss, metrics = model.compute_loss(x1, sc, st, inten, pv, pad_mask=pm)
    assert torch.isfinite(loss)
    loss.backward()
    assert all(p.grad is not None and torch.isfinite(p.grad).all() for p in model.parameters())
    assert metrics["loss"] > 0.0

    # Deterministic sampling with identical seed
    model.eval()
    s1 = model.sample_curves(sc[:1], st[:1], inten[:1], steps=4, cfg_scale=1.5, seed=7)
    s2 = model.sample_curves(sc[:1], st[:1], inten[:1], steps=4, cfg_scale=1.5, seed=7)
    assert s1.shape == (1, T, 6)
    assert torch.allclose(s1, s2, atol=1e-5)

    # Save checkpoint and verify GestureController loads and runs neural path end-to-end
    ckpt_p = tmp_path / "tiny_gesture.pt"
    torch.save({"config": cfg.to_dict(), "state_dict": model.state_dict(), "ema_state_dict": model.state_dict()}, ckpt_p)
    ctrl = GestureController(checkpoint_path=ckpt_p, device="cpu")
    stream = ctrl.generate([{"start_sec": 0.0, "end_sec": 0.6, "pitch": 64, "velocity": 0.8}], duration_sec=0.8, style="vocal", steps=4)
    assert stream.source_model == "tiny_gesture"
    assert stream.num_frames == 80
    assert np.all(np.isfinite(stream.curves))
