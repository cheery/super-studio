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


def _read_wav_stdlib(path: Path) -> tuple[np.ndarray, int]:
    """Pure-stdlib `wave` fallback for PCM WAV files when `soundfile` is not installed."""
    import wave

    with wave.open(str(path), "rb") as wf:
        n_ch = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if n_frames == 0:
        return np.zeros((0, 2), dtype=np.float32), int(sr)
    if sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32)) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        data = v.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")
    return ensure_stereo_f32(data.reshape(-1, max(1, n_ch))), int(sr)


def _write_wav_stdlib(path: Path, audio: np.ndarray, sample_rate: int) -> None:
    """Pure-stdlib `wave` fallback writing 16-bit stereo PCM WAV when `soundfile` is not installed."""
    import wave

    stereo = ensure_stereo_f32(audio)
    pcm16 = np.clip(np.round(stereo * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())


def read_audio_file(path: Path | str, *, target_sr: int | None = None) -> tuple[np.ndarray, int]:
    p = Path(path)
    try:
        import soundfile as sf

        data, sr = sf.read(str(p), dtype="float32", always_2d=True)
        audio = ensure_stereo_f32(data)
    except ImportError:
        audio, sr = _read_wav_stdlib(p)
    if target_sr is not None and int(sr) != int(target_sr):
        audio = resample_linear(audio, int(sr), int(target_sr))
        return audio, int(target_sr)
    return audio, int(sr)


def write_audio_file(path: Path | str, audio: np.ndarray, sample_rate: int, *, subtype: str = "PCM_24") -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        import soundfile as sf

        sf.write(str(p), ensure_stereo_f32(audio), int(sample_rate), subtype=subtype)
    except ImportError:
        _write_wav_stdlib(p, audio, int(sample_rate))


def prepare_reference_mono(
    audio: np.ndarray,
    src_sr: int,
    target_sr: int,
    *,
    max_sec: float = 6.0,
    target_peak: float = 0.89,
) -> np.ndarray:
    """Convert an arbitrary user/studio reference clip to mono float32 at `target_sr`
    and peak-normalize both quiet and loud recordings to `target_peak` (-1 dBFS = 0.89)
    to match the exact training mel distribution of ZeroShotTimbreEncoder (BUG-016)."""
    arr = np.asarray(audio, dtype=np.float32)
    mono = (arr.mean(axis=1) if arr.ndim == 2 else arr).astype(np.float32, copy=False)
    if int(src_sr) != int(target_sr) and len(mono) > 0:
        mono = resample_linear(ensure_stereo_f32(mono), int(src_sr), int(target_sr)).mean(axis=1).astype(np.float32)
    max_samples = max(1, int(round(float(max_sec) * int(target_sr))))
    if len(mono) > max_samples:
        mono = mono[:max_samples]
    peak = float(np.max(np.abs(mono))) if len(mono) > 0 else 0.0
    if peak > 1e-4:
        mono = (mono * (float(target_peak) / peak)).astype(np.float32)
    return mono


def read_audio_peaks(path: Path | str, *, bins: int = 48) -> list[float]:
    """Fast low-allocation waveform envelope peak extraction for UI clip previews (`BUG-029`).

    Reads PCM16 and PCM24 WAVs via stdlib `wave` and subsamples BEFORE integer-to-float
    unpacking (avoiding multi-megabyte stereo float32 allocations), falling back to
    `read_audio_file()` for other formats.
    """
    import wave

    p = Path(path)
    bins = max(1, int(bins))
    try:
        with wave.open(str(p), "rb") as wf:
            n_ch = max(1, int(wf.getnchannels()))
            sampwidth = int(wf.getsampwidth())
            n_frames = int(wf.getnframes())
            if n_frames <= 0:
                return []
            if sampwidth in (2, 3):
                raw = wf.readframes(n_frames)
                frame_bytes = n_ch * sampwidth
                avail_frames = len(raw) // frame_bytes
                if avail_frames <= 0:
                    return []
                if sampwidth == 2:
                    frames = np.frombuffer(raw, dtype="<i2", count=avail_frames * n_ch).reshape(avail_frames, n_ch)
                    if avail_frames < bins:
                        mx_val = float(max(abs(int(frames.max())), abs(int(frames.min())))) / 32768.0
                        return [max(0.08, min(1.0, mx_val))] * bins
                    stride = avail_frames // bins
                    sub = max(1, stride // 256)
                    trimmed = frames[: stride * bins].reshape(bins, stride, n_ch)[:, ::sub, :]
                    mx_per_bin = np.maximum(
                        np.abs(trimmed.max(axis=(1, 2)).astype(np.int32)),
                        np.abs(trimmed.min(axis=(1, 2)).astype(np.int32)),
                    ).astype(np.float32)
                else:
                    # 24-bit little-endian PCM: subsample bytes FIRST, then unpack top 16 bits
                    # (96 dB dynamic range for visual waveforms at ~140x less CPU work).
                    u8 = np.frombuffer(raw, dtype=np.uint8, count=avail_frames * frame_bytes).reshape(
                        avail_frames, n_ch, 3
                    )
                    if avail_frames < bins:
                        s16 = u8[..., 1].astype(np.int32) | (u8[..., 2].view(np.int8).astype(np.int32) << 8)
                        mx_val = float(max(abs(int(s16.max())), abs(int(s16.min())))) / 32768.0
                        return [max(0.08, min(1.0, mx_val))] * bins
                    stride = avail_frames // bins
                    sub = max(1, stride // 256)
                    sub_u8 = u8[: stride * bins].reshape(bins, stride, n_ch, 3)[:, ::sub, :, :]
                    s16 = sub_u8[..., 1].astype(np.int32) | (sub_u8[..., 2].view(np.int8).astype(np.int32) << 8)
                    mx_per_bin = np.maximum(
                        np.abs(s16.max(axis=(1, 2))),
                        np.abs(s16.min(axis=(1, 2))),
                    ).astype(np.float32)
                mx = float(np.max(mx_per_bin)) or 1.0
                return [max(0.08, min(1.0, float(v) / mx)) for v in mx_per_bin]
    except (wave.Error, OSError, ValueError):
        pass

    pcm, _sr = read_audio_file(p)
    if len(pcm) == 0:
        return []
    frames = ensure_stereo_f32(pcm)
    if len(frames) < bins:
        pk = float(np.max(np.abs(frames)))
        return [max(0.08, min(1.0, pk))] * bins
    stride = len(frames) // bins
    sub = max(1, stride // 256)
    trimmed = frames[: stride * bins].reshape(bins, stride, 2)[:, ::sub, :]
    mx_per_bin = np.maximum(np.abs(trimmed.max(axis=(1, 2))), np.abs(trimmed.min(axis=(1, 2))))
    mx = float(np.max(mx_per_bin)) or 1.0
    return [max(0.08, min(1.0, float(v) / mx)) for v in mx_per_bin]
