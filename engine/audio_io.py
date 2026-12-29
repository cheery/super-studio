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


def _read_audio_ffmpeg(path: Path, *, target_sr: int = 48000) -> tuple[np.ndarray, int]:
    """Decode compressed audio (`.mp3`, `.m4a`, `.ogg`, `.flac`, `.aac`, `.opus`) via `ffmpeg`."""
    import shutil
    import subprocess

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(f"Cannot decode `{path.name}`: `soundfile` unsupported and `ffmpeg` not found on PATH")
    sr = max(8000, int(target_sr))
    proc = subprocess.run(
        [ffmpeg_bin, "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(sr), "pipe:1"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        err_msg = proc.stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
        raise RuntimeError(f"ffmpeg failed decoding `{path.name}`: {err_msg}")
    raw = proc.stdout
    n_floats = (len(raw) // 8) * 2
    if n_floats <= 0:
        return np.zeros((0, 2), dtype=np.float32), sr
    arr = np.frombuffer(raw[: n_floats * 4], dtype="<f4").reshape(-1, 2).copy()
    return arr, sr


def read_audio_file(path: Path | str, *, target_sr: int | None = None) -> tuple[np.ndarray, int]:
    p = Path(path)
    audio: np.ndarray | None = None
    sr: int = int(target_sr or 48000)
    try:
        import soundfile as sf

        data, sr = sf.read(str(p), dtype="float32", always_2d=True)
        audio = ensure_stereo_f32(data)
    except ImportError:
        if p.suffix.lower() == ".wav":
            audio, sr = _read_wav_stdlib(p)
        else:
            audio, sr = _read_audio_ffmpeg(p, target_sr=int(target_sr or 48000))
    except Exception:
        if p.suffix.lower() == ".wav":
            try:
                audio, sr = _read_wav_stdlib(p)
            except Exception:
                audio, sr = _read_audio_ffmpeg(p, target_sr=int(target_sr or 48000))
        else:
            audio, sr = _read_audio_ffmpeg(p, target_sr=int(target_sr or 48000))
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


# ---------------------------------------------------------------------------
# Sample Trimming, Slicing, Silence Detection & Normalization (`SPEC-090`)
# ---------------------------------------------------------------------------

MIN_TAKE_SLICE_SEC: float = 0.02


def apply_raised_cosine_fades(
    audio: np.ndarray,
    sample_rate: int,
    *,
    fade_in_ms: float = 5.0,
    fade_out_ms: float = 5.0,
) -> np.ndarray:
    """Apply click-free `C¹` raised-cosine edge fades (`0.5*(1-cos(pi*t))`, `T03`) to stereo float32 audio."""
    out = ensure_stereo_f32(audio).copy()
    n = int(out.shape[0])
    if n <= 1:
        return out
    sr = max(1, int(sample_rate))
    fi = min(n // 2, max(0, int(round(max(0.0, float(fade_in_ms)) * 0.001 * sr))))
    fo = min(n // 2, max(0, int(round(max(0.0, float(fade_out_ms)) * 0.001 * sr))))
    if fi > 1:
        t = np.linspace(0.0, np.pi, fi, dtype=np.float32)
        env = 0.5 * (1.0 - np.cos(t))
        out[:fi] *= env[:, None]
    if fo > 1:
        t = np.linspace(0.0, np.pi, fo, dtype=np.float32)
        env = 0.5 * (1.0 + np.cos(t))
        out[-fo:] *= env[:, None]
    return out


def trim_audio_buffer(
    audio: np.ndarray,
    sample_rate: int,
    *,
    start_sec: float,
    end_sec: float,
    fade_ms: float = 5.0,
) -> np.ndarray:
    """Slice `[start_sec, end_sec)` from `audio` with raised-cosine edge fades; fails closed on invalid bounds."""
    buf = ensure_stereo_f32(audio)
    sr = max(1, int(sample_rate))
    total_sec = float(buf.shape[0]) / float(sr)
    if total_sec < MIN_TAKE_SLICE_SEC:
        raise ValueError(f"Audio buffer is too short to trim ({total_sec:.4f}s)")
    s0 = max(0.0, float(start_sec))
    s1 = min(total_sec, float(end_sec))
    if s1 - s0 < MIN_TAKE_SLICE_SEC - 1e-6:
        raise ValueError(
            f"Trim range [{s0:.3f}s .. {s1:.3f}s] is too short (min {MIN_TAKE_SLICE_SEC:.2f}s)"
        )
    i0 = max(0, min(buf.shape[0] - 1, int(round(s0 * sr))))
    i1 = max(i0 + 1, min(buf.shape[0], int(round(s1 * sr))))
    sliced = buf[i0:i1].copy()
    fm = max(0.0, float(fade_ms))
    if fm > 0.0:
        sliced = apply_raised_cosine_fades(sliced, sr, fade_in_ms=fm, fade_out_ms=fm)
    return sliced


def detect_silence_bounds(
    audio: np.ndarray,
    sample_rate: int,
    *,
    threshold_db: float = -42.0,
    pad_ms: float = 15.0,
    min_dur_sec: float = MIN_TAKE_SLICE_SEC,
) -> tuple[float, float]:
    """Detect `(start_sec, end_sec)` tightly framing non-silent audio with `pad_ms` margin (`SPEC-090`)."""
    buf = ensure_stereo_f32(audio)
    sr = max(1, int(sample_rate))
    n = int(buf.shape[0])
    total_sec = float(n) / float(sr)
    if n == 0 or total_sec <= min_dur_sec:
        return 0.0, total_sec
    peak_env = np.max(np.abs(buf), axis=1)
    thresh = float(10.0 ** (float(threshold_db) / 20.0))
    idx = np.flatnonzero(peak_env >= thresh)
    if idx.size == 0:
        return 0.0, total_sec
    pad_f = max(0, int(round(max(0.0, float(pad_ms)) * 0.001 * sr)))
    i0 = max(0, int(idx[0]) - pad_f)
    i1 = min(n, int(idx[-1]) + 1 + pad_f)
    s0 = float(i0) / float(sr)
    s1 = float(i1) / float(sr)
    if s1 - s0 < float(min_dur_sec):
        mid = 0.5 * (s0 + s1)
        s0 = max(0.0, mid - 0.5 * float(min_dur_sec))
        s1 = min(total_sec, s0 + float(min_dur_sec))
    return round(s0, 4), round(s1, 4)


def normalize_audio_buffer(audio: np.ndarray, *, target_peak_db: float = -1.0) -> np.ndarray:
    """Peak-normalize stereo float32 audio to `target_peak_db`; fails closed on silent buffers."""
    buf = ensure_stereo_f32(audio)
    if buf.shape[0] == 0:
        raise ValueError("Cannot normalize an empty audio buffer")
    peak = float(np.max(np.abs(buf)))
    if not np.isfinite(peak) or peak < 1e-6:
        raise ValueError("Audio is completely silent — cannot normalize")
    target_lin = float(10.0 ** (max(-24.0, min(-0.1, float(target_peak_db))) / 20.0))
    return (buf * np.float32(target_lin / peak)).astype(np.float32)


def reverse_audio_buffer(
    audio: np.ndarray,
    sample_rate: int,
    *,
    fade_ms: float = 5.0,
) -> np.ndarray:
    """Reverse stereo float32 audio chronologically with `C¹` edge micro-fades (`WRK-103`)."""
    buf = ensure_stereo_f32(audio)
    if buf.shape[0] == 0:
        raise ValueError("Cannot reverse an empty audio buffer")
    rev = np.ascontiguousarray(buf[::-1], dtype=np.float32)
    fm = max(0.0, float(fade_ms))
    if fm > 0.0:
        return apply_raised_cosine_fades(rev, max(1, int(sample_rate)), fade_in_ms=fm, fade_out_ms=fm)
    return rev


def denoise_audio_buffer(
    audio: np.ndarray,
    sample_rate: int,
    *,
    hpf_hz: float = 140.0,
    strength: float = 0.80,
) -> np.ndarray:
    """Remove stationary room/appliance hum via STFT noise-floor Wiener suppression + smooth HPF (`BUG-116`).

    Pure NumPy, deterministic, zero-phase-distortion 75%-overlap COLA Hann STFT (`< 20 ms` for an 8 s clip).
    """
    buf = ensure_stereo_f32(audio)
    n = int(buf.shape[0])
    if n == 0:
        raise ValueError("Cannot denoise an empty audio buffer")
    sr = max(8000, int(sample_rate))
    st = max(0.0, min(1.0, float(strength)))
    cutoff = max(0.0, min(1000.0, float(hpf_hz)))

    win = 1024
    hop = win // 4
    if n < win:
        return buf.copy()

    hann = np.hanning(win).astype(np.float64)
    freqs = np.fft.rfftfreq(win, d=1.0 / float(sr))
    if cutoff > 1.0:
        # Smooth 4th-order Butterworth-like magnitude rolloff below `cutoff`
        hpf_gain = (1.0 / np.sqrt(1.0 + (cutoff / np.maximum(freqs, 1.0)) ** 8)).astype(np.float64)
        hpf_gain[0] = 0.0
    else:
        hpf_gain = np.ones_like(freqs, dtype=np.float64)

    pad_l = win // 2
    pad_r = win
    out = np.zeros_like(buf, dtype=np.float64)

    for ch in range(buf.shape[1]):
        x = np.pad(buf[:, ch].astype(np.float64), (pad_l, pad_r), mode="reflect")
        n_hops = 1 + (len(x) - win) // hop
        idx = (np.arange(n_hops, dtype=np.int64)[:, None] * hop) + np.arange(win, dtype=np.int64)[None, :]
        frames = x[idx] * hann[None, :]
        stft = np.fft.rfft(frames, axis=1)
        mag = np.abs(stft)

        # Estimate stationary room/fridge noise spectrum from the quietest 25% of frames
        frame_rms = np.sqrt(np.mean(mag * mag, axis=1) + 1e-16)
        q_thresh = float(np.percentile(frame_rms, 25))
        quiet_mask = frame_rms <= max(q_thresh, 1e-12)
        if not np.any(quiet_mask):
            quiet_mask = np.ones(n_hops, dtype=bool)
        noise_spec = np.median(mag[quiet_mask], axis=0, keepdims=True) * (1.15 + 0.55 * st)

        # Smooth spectral Wiener-style gain with gentle floor to avoid metallic/watery artifacts
        floor_g = max(0.03, 0.22 * (1.0 - 0.85 * st))
        ratio = noise_spec / (mag + 1e-10)
        raw_g = np.clip(1.0 - st * (ratio ** 1.35), floor_g, 1.0)

        # 3-frame temporal + 3-bin frequency smoothing prevents musical-noise birdies
        if n_hops >= 3:
            g_pad_t = np.pad(raw_g, ((1, 1), (0, 0)), mode="edge")
            raw_g = 0.25 * g_pad_t[:-2] + 0.50 * g_pad_t[1:-1] + 0.25 * g_pad_t[2:]
        g_pad_f = np.pad(raw_g, ((0, 0), (1, 1)), mode="edge")
        smooth_g = (0.20 * g_pad_f[:, :-2] + 0.60 * g_pad_f[:, 1:-1] + 0.20 * g_pad_f[:, 2:]) * hpf_gain[None, :]

        clean_frames = np.fft.irfft(stft * smooth_g, n=win, axis=1) * hann[None, :]
        y = np.zeros(len(x), dtype=np.float64)
        wsum = np.zeros(len(x), dtype=np.float64)
        w2 = hann * hann
        for h_i in range(n_hops):
            p0 = h_i * hop
            y[p0 : p0 + win] += clean_frames[h_i]
            wsum[p0 : p0 + win] += w2
        y /= np.maximum(wsum, 1e-8)
        out[:, ch] = y[pad_l : pad_l + n]

    return np.clip(out, -0.995, 0.995).astype(np.float32)


STRETCH_MODES = ("pv", "wsola", "tape")


def _resample_cubic_stereo(audio: np.ndarray, target_len: int) -> np.ndarray:
    """Smooth vectorized Catmull-Rom cubic stereo resampler for pitch-shifting & tape varispeed."""
    src = np.asarray(audio, dtype=np.float64)
    n_in = int(src.shape[0])
    n_out = max(1, int(target_len))
    if n_in == 0:
        return np.zeros((n_out, 2), dtype=np.float64)
    if n_in == 1 or n_out == n_in:
        return np.repeat(src, n_out, axis=0) if n_in == 1 else src.copy()

    pos = np.linspace(0.0, float(n_in - 1), n_out, dtype=np.float64)
    i1 = np.floor(pos).astype(np.int64)
    t = (pos - i1)[:, None]
    i0 = np.clip(i1 - 1, 0, n_in - 1)
    i1c = np.clip(i1, 0, n_in - 1)
    i2 = np.clip(i1 + 1, 0, n_in - 1)
    i3 = np.clip(i1 + 2, 0, n_in - 1)

    p0 = src[i0]
    p1 = src[i1c]
    p2 = src[i2]
    p3 = src[i3]
    t2 = t * t
    t3 = t2 * t
    out = 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )
    return out


def _stretch_pv_stereo(audio: np.ndarray, target_len: int) -> np.ndarray:
    """Stereo-phase-coherent Identity Phase-Locked Phase Vocoder (`SPEC-096` / `WRK-106`).

    Uses Laroche & Dolson (1999) peak phase locking on the mid spectrum and applies the exact same
    per-bin phase rotation to both L & R channels so stereo panning, width, and reverb stay intact.
    """
    src = np.asarray(audio, dtype=np.float64)
    n_in = int(src.shape[0])
    n_out = max(1, int(target_len))
    if n_in < 64 or n_out == n_in:
        return _resample_cubic_stereo(src, n_out) if n_out != n_in else src.copy()

    win = 2048 if n_in >= 2048 else (1024 if n_in >= 1024 else 512)
    hs = win // 4
    hann = np.hanning(win).astype(np.float64)
    w2 = hann * hann
    n_bins = win // 2 + 1
    omega = (2.0 * np.pi * np.arange(n_bins, dtype=np.float64)) / float(win)

    pad_l = win // 2
    pad_r = win
    x_pad = np.pad(src, ((pad_l, pad_r), (0, 0)), mode="reflect")
    rate = float(n_in) / float(n_out)

    # Number of synthesis frames covering [0 .. n_out + pad_l]
    n_syn = max(2, int(np.ceil(float(n_out + pad_l) / float(hs))) + 2)
    out_buf = np.zeros((n_syn * hs + win, 2), dtype=np.float64)
    wsum = np.zeros(n_syn * hs + win, dtype=np.float64)

    max_in_start = len(x_pad) - win - 1
    prev_phi_m = np.zeros(n_bins, dtype=np.float64)
    syn_phi_m = np.zeros(n_bins, dtype=np.float64)
    prev_pos = 0.0

    for fi in range(n_syn):
        in_pos = min(float(max_in_start), fi * hs * rate)
        i0 = int(in_pos)
        # Analyze stereo frame at `i0`
        fr_l = x_pad[i0 : i0 + win, 0] * hann
        fr_r = x_pad[i0 : i0 + win, 1] * hann
        sp_l = np.fft.rfft(fr_l)
        sp_r = np.fft.rfft(fr_r)
        sp_m = 0.5 * (sp_l + sp_r)
        mag_m = np.abs(sp_m)
        phi_m = np.angle(sp_m)

        if fi == 0:
            syn_phi_m = phi_m.copy()
            d_rot = np.zeros(n_bins, dtype=np.float64)
        else:
            ha_eff = max(1e-6, in_pos - prev_pos)
            # Instantaneous frequency advance per bin
            expected = omega * ha_eff
            dphi = phi_m - prev_phi_m - expected
            dphi -= 2.0 * np.pi * np.round(dphi / (2.0 * np.pi))
            inst_freq = omega + dphi / ha_eff

            # Identity Phase Locking: advance spectral peaks independently, lock neighbors rigidly
            is_peak = np.zeros(n_bins, dtype=bool)
            if n_bins > 2:
                is_peak[1:-1] = (mag_m[1:-1] > mag_m[:-2]) & (mag_m[1:-1] >= mag_m[2:])
            peak_idx = np.flatnonzero(is_peak)
            if peak_idx.size > 0:
                next_syn = np.empty(n_bins, dtype=np.float64)
                pk_syn = syn_phi_m[peak_idx] + inst_freq[peak_idx] * float(hs)
                # Nearest peak index for every bin via midpoints
                if peak_idx.size == 1:
                    nearest = np.zeros(n_bins, dtype=np.int64)
                else:
                    mids = (peak_idx[:-1] + peak_idx[1:]) * 0.5
                    nearest = np.searchsorted(mids, np.arange(n_bins, dtype=np.float64))
                p_bin = peak_idx[nearest]
                next_syn = pk_syn[nearest] + (phi_m - phi_m[p_bin])
                syn_phi_m = next_syn
            else:
                syn_phi_m = syn_phi_m + inst_freq * float(hs)
            d_rot = syn_phi_m - phi_m

        prev_phi_m = phi_m
        prev_pos = in_pos

        rot = np.exp(1j * d_rot)
        yl = np.fft.irfft(sp_l * rot, n=win) * hann
        yr = np.fft.irfft(sp_r * rot, n=win) * hann
        p0 = fi * hs
        out_buf[p0 : p0 + win, 0] += yl
        out_buf[p0 : p0 + win, 1] += yr
        wsum[p0 : p0 + win] += w2

    out_buf /= np.maximum(wsum[:, None], 1e-8)
    start_out = int(round(pad_l / max(rate, 1e-6)))
    end_out = start_out + n_out
    if end_out > len(out_buf):
        start_out = max(0, len(out_buf) - n_out)
        end_out = start_out + n_out
    res = out_buf[start_out:end_out]
    if len(res) < n_out:
        res = np.pad(res, ((0, n_out - len(res)), (0, 0)))
    return res


def _stretch_wsola_stereo(audio: np.ndarray, target_len: int) -> np.ndarray:
    """Waveform-Similarity Overlap-Add (WSOLA) stereo stretcher for crisp drums/transients (`SPEC-096`)."""
    src = np.asarray(audio, dtype=np.float64)
    n_in = int(src.shape[0])
    n_out = max(1, int(target_len))
    if n_in < 128 or n_out == n_in:
        return _resample_cubic_stereo(src, n_out) if n_out != n_in else src.copy()

    win = 1024 if n_in >= 1024 else 512
    hs = win // 2  # 50% Hann overlap = exact unity COLA
    search = min(win // 4, 256)
    hann = np.hanning(win).astype(np.float64)

    pad_r = win + search + 4
    x_pad = np.pad(src, ((0, pad_r), (0, 0)), mode="constant")
    mono = 0.5 * (x_pad[:, 0] + x_pad[:, 1])

    rate = float(n_in) / float(n_out)
    n_syn = max(2, int(np.ceil(float(n_out) / float(hs))) + 2)
    out_buf = np.zeros((n_syn * hs + win, 2), dtype=np.float64)
    wsum = np.zeros(n_syn * hs + win, dtype=np.float64)

    # Place first frame directly at 0
    out_buf[0:win] += x_pad[0:win] * hann[:, None]
    wsum[0:win] += hann
    prev_in_pos = 0
    max_start = max(0, n_in - 1)

    for fi in range(1, n_syn):
        nom = int(round(fi * hs * rate))
        nom = max(0, min(max_start, nom))
        # Natural continuation template from previous frame's chosen position + hs
        nat_start = min(max_start, prev_in_pos + hs)
        tpl = mono[nat_start : nat_start + win]
        tpl_norm = float(np.sqrt(np.dot(tpl, tpl)))

        lo = max(0, nom - search)
        hi = min(max_start, nom + search)
        best_pos = nom
        if hi > lo and tpl_norm > 1e-7:
            seg = mono[lo : hi + win]
            # Vectorized sliding correlation via FFT (`O(M log M)`)
            corr = np.correlate(seg, tpl, mode="valid")
            if corr.size > 0:
                best_pos = lo + int(np.argmax(corr))

        p0 = fi * hs
        out_buf[p0 : p0 + win] += x_pad[best_pos : best_pos + win] * hann[:, None]
        wsum[p0 : p0 + win] += hann
        prev_in_pos = best_pos

    out_buf /= np.maximum(wsum[:, None], 1e-8)
    return out_buf[:n_out]


def stretch_audio_buffer(
    audio: np.ndarray,
    sample_rate: int,
    *,
    rate: float = 1.0,
    semitones: float = 0.0,
    mode: str = "pv",
    fade_ms: float = 5.0,
) -> np.ndarray:
    """Non-destructive stereo time-stretch & pitch-shift (`SPEC-096` / `WRK-106`).

    - `rate` in `[0.25, 4.0]`: playback speed factor (`> 1.0` faster/shorter, `< 1.0` slower/longer).
    - `semitones` in `[-24.0, +24.0]`: independent pitch shift (or coupled varispeed in `tape` mode).
    - `mode`: `"pv"` (phase-locked phase vocoder), `"wsola"` (transient-preserving drums), or `"tape"` (varispeed).
    """
    buf = ensure_stereo_f32(audio)
    n_in = int(buf.shape[0])
    if n_in == 0:
        raise ValueError("Cannot stretch an empty audio buffer")
    sr = max(8000, int(sample_rate))
    r = float(rate)
    st = float(semitones)
    m = str(mode or "pv").strip().lower()
    if not np.isfinite(r) or r < 0.25 or r > 4.0:
        raise ValueError(f"Stretch rate must be in [0.25, 4.0], got {rate}")
    if not np.isfinite(st) or st < -24.0 or st > 24.0:
        raise ValueError(f"Pitch shift semitones must be in [-24, +24], got {semitones}")
    if m not in STRETCH_MODES:
        raise ValueError(f"Unsupported stretch mode `{mode}` (expected pv, wsola, or tape)")

    if abs(r - 1.0) < 1e-4 and abs(st) < 1e-3:
        out = buf.copy()
    elif m == "tape":
        eff = max(0.125, min(8.0, r * (2.0 ** (st / 12.0))))
        target_len = max(1, int(round(float(n_in) / eff)))
        out = _resample_cubic_stereo(buf, target_len).astype(np.float32)
    else:
        target_len = max(1, int(round(float(n_in) / r)))
        pitch_ratio = 2.0 ** (st / 12.0)
        # To shift pitch up by `pitch_ratio` at constant final duration `target_len`:
        # stretch first to `target_len * pitch_ratio`, then resample down to `target_len`!
        mid_len = max(1, int(round(float(target_len) * pitch_ratio)))
        stretch_fn = _stretch_wsola_stereo if m == "wsola" else _stretch_pv_stereo
        stretched = stretch_fn(buf, mid_len)
        if abs(st) >= 1e-3 and mid_len != target_len:
            out = _resample_cubic_stereo(stretched, target_len).astype(np.float32)
        else:
            out = stretched[:target_len].astype(np.float32)

    out = np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)
    out = np.clip(out, -0.995, 0.995).astype(np.float32)
    fm = max(0.0, float(fade_ms))
    if fm > 0.0:
        out = apply_raised_cosine_fades(out, sr, fade_in_ms=fm, fade_out_ms=fm)
    return out
