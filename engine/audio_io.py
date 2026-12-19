"""Lightweight stereo float32 audio I/O & resampling helpers (zero external DAW dependencies)."""
from __future__ import annotations

from pathlib import Path

import numpy as np


def ensure_stereo_f32(audio: np.ndarray) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        return np.stack([arr, arr], axis=-1)
    if arr.shape[1] == 1:
        return np.repeat(arr, 2, axis=1)
    if arr.shape[1] > 2:
        return arr[:, :2].copy()
    return arr


def resample_linear(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or len(audio) == 0:
        return ensure_stereo_f32(audio)
    arr = ensure_stereo_f32(audio)
    n_out = max(1, int(round(len(arr) * (float(dst_sr) / float(src_sr)))))
    x_old = np.linspace(0.0, 1.0, len(arr), dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, n_out, dtype=np.float64)
    out = np.empty((n_out, 2), dtype=np.float32)
    out[:, 0] = np.interp(x_new, x_old, arr[:, 0])
    out[:, 1] = np.interp(x_new, x_old, arr[:, 1])
    return out


def read_audio_file(path: Path | str, *, target_sr: int | None = None) -> tuple[np.ndarray, int]:
    import soundfile as sf

    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    audio = ensure_stereo_f32(data)
    if target_sr is not None and int(sr) != int(target_sr):
        audio = resample_linear(audio, int(sr), int(target_sr))
        return audio, int(target_sr)
    return audio, int(sr)


def write_audio_file(path: Path | str, audio: np.ndarray, sample_rate: int, *, subtype: str = "PCM_24") -> None:
    import soundfile as sf

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(p), ensure_stereo_f32(audio), int(sample_rate), subtype=subtype)
