"""Zero-GIL native real-time audio engine reusing Gestate's `host.c` (`SPEC-014` Phase 1).

Compiles `~/gestate/gestate/host.c` + `engine/native/studio_audio_slots.c` once via `clang`
into a shared C library loaded via stdlib `ctypes` (zero Python in the audio callback, zero
GIL contention, zero GC pauses):
  - Lock-free `publish()` with 40 ms click-free crossfades on Track/FX/Clip rebuilds
  - Tactile `< 10 ms` live fader/pan/mute/solo & Piano Roll note auditioning via control block
  - Live master Peak, RMS, 8-band spectrum, and per-channel stereo VU metering
  - Direct ALSA playback (`libasound2-dev`) with `pw-play`/`paplay`/`aplay` pipe fallback
  - Deterministic headless `fill(frames)` and `GESTATE_HOST_TAP` verification without sound cards
"""
from __future__ import annotations

import atexit
from collections import deque
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from typing import Any, Sequence

import numpy as np

from .audio_io import ensure_stereo_f32

STUDIO_MAX_CHANNELS = 32
DEFAULT_SAMPLE_RATE = 48000
DEFAULT_BLOCK_FRAMES = 512
DEFAULT_FADE_MS = 40
DEFAULT_LATENCY_MS = 64

PLAYERS: dict[str, list[str]] = {
    "pw-play": [
        "pw-play",
        "--format=f32",
        "--rate={rate}",
        "--channels={channels}",
        "--latency={latency_ms}ms",
        "-",
    ],
    "paplay": [
        "paplay",
        "--raw",
        "--format=float32le",
        "--rate={rate}",
        "--channels={channels}",
        "--latency={latency_bytes}",
    ],
    "aplay": [
        "aplay",
        "-q",
        "-f",
        "FLOAT_LE",
        "-r",
        "{rate}",
        "-c",
        "{channels}",
        "-t",
        "raw",
        "--buffer-time={latency_us}",
        "-",
    ],
}


class LiveAudioError(RuntimeError):
    """Raised when the native audio host cannot compile or initialize."""


class StudioAuditionCmd(ctypes.Structure):
    _fields_ = [
        ("freq_hz", ctypes.c_double),
        ("velocity", ctypes.c_float),
        ("dur_sec", ctypes.c_float),
    ]


class StudioSampleCmd(ctypes.Structure):
    _fields_ = [
        ("pcm", ctypes.c_void_p),
        ("frames", ctypes.c_int64),
        ("gain", ctypes.c_float),
        ("pitch", ctypes.c_int32),
        ("release_only", ctypes.c_int32),
    ]


class StudioControlBlock(ctypes.Structure):
    _fields_ = [
        ("master_gain", ctypes.c_double),
        ("ch_gain", ctypes.c_double * STUDIO_MAX_CHANNELS),
        ("ch_pan", ctypes.c_double * STUDIO_MAX_CHANNELS),
        ("ch_mute", ctypes.c_int32 * STUDIO_MAX_CHANNELS),
        ("ch_solo", ctypes.c_int32 * STUDIO_MAX_CHANNELS),
        ("any_solo", ctypes.c_int32),
        ("mix_enabled", ctypes.c_int32),
        ("notes_enabled", ctypes.c_int32),
        ("aud_write", ctypes.c_uint32),
        ("aud_read", ctypes.c_uint32),
        ("aud_ring", StudioAuditionCmd * 64),
        ("rec_enabled", ctypes.c_int32),
        ("rec_cap", ctypes.c_uint32),
        ("rec_write", ctypes.c_uint32),
        ("rec_read", ctypes.c_uint32),
        ("rec_buf", ctypes.c_void_p),
        ("rec_host", ctypes.c_void_p),
        ("rec_last_host_frame", ctypes.c_int64),
        ("mon_mono", ctypes.c_int32),
        ("mon_laptop", ctypes.c_int32),
        ("smp_write", ctypes.c_uint32),
        ("smp_read", ctypes.c_uint32),
        ("smp_ring", StudioSampleCmd * 64),
        ("ana_cap", ctypes.c_uint32),
        ("ana_write", ctypes.c_uint32),
        ("ana_buf", ctypes.c_void_p),
        ("ana_last_host_frame", ctypes.c_int64),
        ("m_comp_enabled", ctypes.c_int32),
        ("m_lim_enabled", ctypes.c_int32),
        ("m_comp_thresh_db", ctypes.c_double),
        ("m_comp_ratio", ctypes.c_double),
        ("m_comp_atk_coeff", ctypes.c_double),
        ("m_comp_rel_coeff", ctypes.c_double),
        ("m_comp_makeup_lin", ctypes.c_double),
        ("m_lim_ceil", ctypes.c_double),
    ]


_SPECTRUM_NUM_BANDS = 32
_ANA_RING_CAP = 4096
_FFT_SIZE = 2048


class LiveSpectrumLufsTracker:
    """Poll-thread 32-band log-FFT spectrum + ITU-R BS.1770-4 K-weighted live LUFS tracker (`SPEC-095`)."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE, *, num_bands: int = _SPECTRUM_NUM_BANDS) -> None:
        self.sr = max(8000, int(sample_rate))
        self.num_bands = max(8, int(num_bands))
        self._hann = np.hanning(_FFT_SIZE).astype(np.float32)
        self._hann_norm = float(np.sum(self._hann)) * 0.5
        freqs = np.fft.rfftfreq(_FFT_SIZE, d=1.0 / float(self.sr))
        edges = np.geomspace(20.0, min(20000.0, self.sr * 0.48), self.num_bands + 1)
        self._band_bins: list[tuple[int, int]] = []
        for k in range(self.num_bands):
            i0 = int(np.searchsorted(freqs, edges[k], side="left"))
            i1 = int(np.searchsorted(freqs, edges[k + 1], side="right"))
            i0 = max(1, min(len(freqs) - 1, i0))
            i1 = max(i0 + 1, min(len(freqs), i1))
            self._band_bins.append((i0, i1))

        self.spectrum_db = [-60.0] * self.num_bands
        self.spectrum_peak_db = [-60.0] * self.num_bands
        self.peak_db = -96.0
        self.lufs_momentary = -70.0
        self.lufs_short = -70.0
        self.lufs_integrated = -70.0

        # ITU-R BS.1770-4 Stage-1 (+4 dB shelf @ 1681.97 Hz) & Stage-2 (38.14 Hz RLB HPF)
        self._k1 = self._k_shelf_coeffs(self.sr)
        self._k2 = self._k_hpf_coeffs(self.sr)
        self._k_sections = np.ascontiguousarray(np.array([self._k1, self._k2], dtype=np.float64))
        self._k_state = np.zeros((2, 4), dtype=np.float64)
        self._z1 = np.zeros((2, 2), dtype=np.float64)  # fallback states
        self._z2 = np.zeros((2, 2), dtype=np.float64)
        self._native_lib: Any = None

        self._block_len = max(1, int(round(self.sr * 0.100)))  # 100 ms blocks
        self._acc_sq = 0.0
        self._acc_n = 0
        self._blocks_100ms: deque[float] = deque(maxlen=30)   # 3.0 s short-term window
        self._int_blocks: list[float] = []                    # 400 ms overlapping blocks for integrated LUFS

    @staticmethod
    def _k_shelf_coeffs(sr: int) -> tuple[float, float, float, float, float]:
        # Exact ITU-R BS.1770-4 pre-filter via bilinear transform
        import math
        db = 3.999843853973347
        f0 = 1681.974450955533
        Q = 0.7071752369554196
        K = math.tan(math.pi * f0 / float(sr))
        Vh = 10.0 ** (db / 20.0)
        Vb = Vh ** 0.4996667741545416
        a0 = 1.0 + K / Q + K * K
        b0 = (Vh + Vb * K / Q + K * K) / a0
        b1 = 2.0 * (K * K - Vh) / a0
        b2 = (Vh - Vb * K / Q + K * K) / a0
        a1 = 2.0 * (K * K - 1.0) / a0
        a2 = (1.0 - K / Q + K * K) / a0
        return (b0, b1, b2, a1, a2)

    @staticmethod
    def _k_hpf_coeffs(sr: int) -> tuple[float, float, float, float, float]:
        import math
        f0 = 38.13547087602444
        Q = 0.5003270373238773
        K = math.tan(math.pi * f0 / float(sr))
        a0 = 1.0 + K / Q + K * K
        return (1.0 / a0, -2.0 / a0, 1.0 / a0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0)

    @staticmethod
    def _biquad_block(x: np.ndarray, c: tuple[float, float, float, float, float], z: np.ndarray) -> np.ndarray:
        b0, b1, b2, a1, a2 = c
        y = np.empty_like(x, dtype=np.float64)
        z0 = z[0].copy()
        z1 = z[1].copy()
        for i in range(x.shape[0]):
            xi = x[i]
            yi = b0 * xi + z0
            z0 = b1 * xi - a1 * yi + z1
            z1 = b2 * xi - a2 * yi
            y[i] = yi
        z[0] = np.where(np.abs(z0) < 1e-24, 0.0, z0)
        z[1] = np.where(np.abs(z1) < 1e-24, 0.0, z1)
        return y

    @staticmethod
    def _power_to_lufs(mean_sq_sum: float) -> float:
        if not np.isfinite(mean_sq_sum) or mean_sq_sum <= 1e-10:
            return -70.0
        return max(-70.0, min(6.0, float(-0.691 + 10.0 * np.log10(mean_sq_sum))))

    def reset_integrated(self) -> None:
        self._int_blocks.clear()
        self._blocks_100ms.clear()
        self._acc_sq = 0.0
        self._acc_n = 0
        self._k_state.fill(0.0)
        self._z1.fill(0.0)
        self._z2.fill(0.0)
        self.lufs_momentary = -70.0
        self.lufs_short = -70.0
        self.lufs_integrated = -70.0

    def ingest(self, new_stereo: np.ndarray | None, window_stereo: np.ndarray | None) -> None:
        # 1. Update 32-band FFT spectrum from latest 2048-frame window
        if window_stereo is not None and window_stereo.shape[0] >= _FFT_SIZE:
            seg = window_stereo[-_FFT_SIZE:]
            pk = float(np.max(np.abs(seg)))
            self.peak_db = float(20.0 * np.log10(pk)) if pk > 1e-5 else -96.0
            mono = 0.5 * (seg[:, 0] + seg[:, 1])
            spec = np.abs(np.fft.rfft(mono * self._hann)) / max(1.0, self._hann_norm)
            spec2 = spec * spec
            for k, (i0, i1) in enumerate(self._band_bins):
                e = float(np.max(spec2[i0:i1]))
                raw_db = float(10.0 * np.log10(max(e, 1e-12))) if e > 1e-12 else -60.0
                raw_db = max(-60.0, min(0.0, raw_db))
                prev = self.spectrum_db[k]
                sm = prev + (0.65 if raw_db > prev else 0.24) * (raw_db - prev)
                self.spectrum_db[k] = sm
                self.spectrum_peak_db[k] = max(sm, self.spectrum_peak_db[k] - 0.45)
        else:
            for k in range(self.num_bands):
                self.spectrum_db[k] = max(-60.0, self.spectrum_db[k] - 2.2)
                self.spectrum_peak_db[k] = max(-60.0, self.spectrum_peak_db[k] - 0.65)
            self.peak_db = -96.0

        # 2. Update ITU-R BS.1770 K-weighted LUFS on new frames
        if new_stereo is None or new_stereo.shape[0] == 0:
            return
        x = np.ascontiguousarray(new_stereo, dtype=np.float64)
        if self._native_lib is not None and hasattr(self._native_lib, "studio_biquad_stateful_f64"):
            self._native_lib.studio_biquad_stateful_f64(
                ctypes.c_void_p(x.ctypes.data),
                ctypes.c_int64(x.shape[0]),
                ctypes.c_void_p(self._k_sections.ctypes.data),
                ctypes.c_void_p(self._k_state.ctypes.data),
                ctypes.c_int32(2),
            )
            y2 = x
        else:
            y1 = self._biquad_block(x, self._k1, self._z1)
            y2 = self._biquad_block(y1, self._k2, self._z2)
        # Sum of L^2 + R^2 per sample (ITU-R BS.1770 stereo weights = 1.0, 1.0)
        sq = y2[:, 0] * y2[:, 0] + y2[:, 1] * y2[:, 1]
        pos = 0
        total = sq.shape[0]
        while pos < total:
            need = self._block_len - self._acc_n
            take = min(need, total - pos)
            self._acc_sq += float(np.sum(sq[pos : pos + take]))
            self._acc_n += take
            pos += take
            if self._acc_n >= self._block_len:
                blk_p = self._acc_sq / float(self._block_len)
                self._blocks_100ms.append(blk_p)
                self._acc_sq = 0.0
                self._acc_n = 0
                if len(self._blocks_100ms) >= 4:
                    m_p = float(np.mean(list(self._blocks_100ms)[-4:]))
                    self.lufs_momentary = self._power_to_lufs(m_p)
                    # Absolute gate at -70 LUFS for integrated loudness
                    if self.lufs_momentary > -70.0:
                        self._int_blocks.append(m_p)
                        if len(self._int_blocks) > 12000:
                            self._int_blocks = self._int_blocks[-12000:]
                else:
                    self.lufs_momentary = self._power_to_lufs(float(np.mean(self._blocks_100ms)))
                self.lufs_short = self._power_to_lufs(float(np.mean(self._blocks_100ms)))
                if self._int_blocks:
                    arr_b = np.asarray(self._int_blocks, dtype=np.float64)
                    ungated = self._power_to_lufs(float(np.mean(arr_b)))
                    rel_gate_p = 10.0 ** (((ungated - 10.0) + 0.691) / 10.0)
                    gated = arr_b[arr_b >= rel_gate_p]
                    if gated.size > 0:
                        self.lufs_integrated = self._power_to_lufs(float(np.mean(gated)))
                    else:
                        self.lufs_integrated = ungated


class StudioNoteEvent(ctypes.Structure):
    _fields_ = [
        ("start_frame", ctypes.c_int64),
        ("end_frame", ctypes.c_int64),
        ("freq_hz", ctypes.c_double),
        ("velocity", ctypes.c_float),
    ]


def find_gestate_host_c() -> Path:
    """Locate `gestate/host.c` via env override, sibling `~/gestate`, or vendored fallback."""
    candidates: list[Path] = []
    env_dir = os.environ.get("SUPER_STUDIO_GESTATE_DIR")
    if env_dir:
        p = Path(env_dir).expanduser()
        candidates.extend([p / "gestate" / "host.c", p / "host.c"])

    repo_root = Path(__file__).resolve().parent.parent
    candidates.extend([
        repo_root.parent / "gestate" / "gestate" / "host.c",
        Path.home() / "gestate" / "gestate" / "host.c",
        Path(__file__).resolve().parent / "native" / "host.c",
    ])
    for cand in candidates:
        if cand.is_file():
            return cand
    searched = ", ".join(str(c) for c in candidates)
    raise LiveAudioError(f"Could not locate Gestate host.c (searched: {searched})")


_LIB_LOCK = threading.Lock()
_COMPILED_LIB: ctypes.CDLL | None = None
_COMPILED_DIR: Path | None = None


def load_audio_library() -> ctypes.CDLL:
    """Compile (`clang -O2 -shared -fPIC`) and cache `host.c` + `studio_audio_slots.c` once."""
    global _COMPILED_LIB, _COMPILED_DIR
    with _LIB_LOCK:
        if _COMPILED_LIB is not None:
            return _COMPILED_LIB

        host_c = find_gestate_host_c()
        slots_c = Path(__file__).resolve().parent / "native" / "studio_audio_slots.c"
        if not slots_c.is_file():
            raise LiveAudioError(f"Missing native audio slots source: {slots_c}")

        # Content-hash build dir so rebuilds are deterministic and cleaned up at exit
        h = hashlib.sha256()
        h.update(host_c.read_bytes())
        h.update(slots_c.read_bytes())
        build_dir = Path(tempfile.mkdtemp(prefix=f"super-studio-audio-{h.hexdigest()[:10]}-"))
        atexit.register(shutil.rmtree, build_dir, ignore_errors=True)
        so_path = build_dir / "libsuper_studio_audio.so"

        has_alsa = Path("/usr/include/alsa/asoundlib.h").exists()
        compiler = shutil.which("clang") or shutil.which("gcc") or shutil.which("cc")
        if not compiler:
            raise LiveAudioError("No C compiler (`clang`/`gcc`) found to build live audio host")

        flags = ["-DGESTATE_ALSA", "-lasound"] if has_alsa else []
        cmd = [
            compiler,
            "-O2",
            "-shared",
            "-fPIC",
            str(host_c),
            str(slots_c),
            *flags,
            "-lm",
            "-o",
            str(so_path),
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True)
        except subprocess.CalledProcessError as exc:
            err = exc.stderr.decode("utf-8", errors="replace").strip()
            raise LiveAudioError(f"Failed to compile native audio host: {err}") from exc

        lib = ctypes.CDLL(str(so_path))
        _bind_symbols(lib)

        # Sanity-check Python ctypes struct size matches C `sizeof(studio_control_block)`
        c_size = int(lib.studio_control_block_size())
        py_size = ctypes.sizeof(StudioControlBlock)
        if c_size != py_size:
            raise LiveAudioError(
                f"ABI mismatch: C studio_control_block={c_size} bytes != Python={py_size} bytes"
            )

        _COMPILED_LIB = lib
        _COMPILED_DIR = build_dir
        return lib


def _bind_symbols(lib: ctypes.CDLL) -> None:
    c_vp = ctypes.c_void_p
    c_i32 = ctypes.c_int32
    c_i64 = ctypes.c_int64
    c_f32 = ctypes.c_float
    c_f64 = ctypes.c_double
    c_u32 = ctypes.c_uint

    # Gestate host.c ABI
    lib.gestate_host_new.argtypes = [ctypes.c_int, c_i64, c_vp]
    lib.gestate_host_new.restype = c_vp
    for name in ("gestate_host_install", "gestate_host_publish"):
        fn = getattr(lib, name)
        fn.argtypes = [c_vp, c_vp, c_vp, c_vp]
        fn.restype = None
    lib.gestate_host_fill.argtypes = [c_vp, c_vp, c_i64]
    lib.gestate_host_fill.restype = None
    lib.gestate_host_run.argtypes = [c_vp, ctypes.c_int, c_vp, c_i64, c_i64]
    lib.gestate_host_run.restype = c_i64
    for name in (
        "gestate_host_frames",
        "gestate_host_position",
        "gestate_host_clock",
        "gestate_host_dry",
        "gestate_host_worst_us",
        "gestate_host_take_worst",
        "gestate_host_tap_frames",
    ):
        fn = getattr(lib, name)
        fn.argtypes = [c_vp]
        fn.restype = c_i64
    lib.gestate_host_tap_read.argtypes = [c_vp, c_vp, c_i64]
    lib.gestate_host_tap_read.restype = c_i64
    for name in ("gestate_host_fading", "gestate_host_is_playing", "gestate_host_is_advancing"):
        fn = getattr(lib, name)
        fn.argtypes = [c_vp]
        fn.restype = ctypes.c_int
    for name in ("gestate_host_playing", "gestate_host_watch_peak", "gestate_host_advancing"):
        fn = getattr(lib, name)
        fn.argtypes = [c_vp, ctypes.c_int]
        fn.restype = None
    lib.gestate_host_set_gain.argtypes = [c_vp, c_f64]
    lib.gestate_host_set_gain.restype = None
    lib.gestate_host_seek.argtypes = [c_vp, c_i64]
    lib.gestate_host_seek.restype = None
    lib.gestate_host_loop.argtypes = [c_vp, c_i64, c_i64]
    lib.gestate_host_loop.restype = None
    lib.gestate_host_peak.argtypes = [c_vp]
    lib.gestate_host_peak.restype = c_f32
    lib.gestate_host_rms.argtypes = [c_vp]
    lib.gestate_host_rms.restype = c_f32
    lib.gestate_host_bands.argtypes = []
    lib.gestate_host_bands.restype = ctypes.c_int
    lib.gestate_host_watch_bands.argtypes = [c_vp, ctypes.c_int, c_u32]
    lib.gestate_host_watch_bands.restype = None
    lib.gestate_host_band.argtypes = [c_vp, ctypes.c_int]
    lib.gestate_host_band.restype = c_f32
    lib.gestate_host_open.argtypes = [c_vp, ctypes.c_char_p, c_u32, c_u32]
    lib.gestate_host_open.restype = ctypes.c_int
    lib.gestate_host_run_device.argtypes = [c_vp, c_vp, c_i64, c_i64]
    lib.gestate_host_run_device.restype = c_i64
    lib.gestate_host_has_device.argtypes = []
    lib.gestate_host_has_device.restype = ctypes.c_int
    lib.gestate_host_close_device.argtypes = [c_vp]
    lib.gestate_host_close_device.restype = None
    for name in ("gestate_host_stop", "gestate_host_halt", "gestate_host_free"):
        fn = getattr(lib, name)
        fn.argtypes = [c_vp]
        fn.restype = None

    # Super Studio slot ABI
    lib.studio_control_block_size.argtypes = []
    lib.studio_control_block_size.restype = c_i32
    lib.studio_control_init.argtypes = [c_vp]
    lib.studio_control_init.restype = None
    lib.studio_control_push_audition.argtypes = [c_vp, c_f64, c_f32, c_f32]
    lib.studio_control_push_audition.restype = None
    lib.studio_control_push_sample.argtypes = [c_vp, c_vp, c_i64, c_f32, c_i32, c_i32]
    lib.studio_control_push_sample.restype = None
    lib.studio_slot_new.argtypes = [c_i32]
    lib.studio_slot_new.restype = c_vp
    lib.studio_slot_free.argtypes = [c_vp]
    lib.studio_slot_free.restype = None
    lib.studio_slot_set_channel.argtypes = [c_vp, c_i32, c_vp, c_i64, c_i64, c_vp, c_vp, c_i64]
    lib.studio_slot_set_channel.restype = c_i32
    lib.studio_slot_set_notes.argtypes = [c_vp, c_vp, c_i32]
    lib.studio_slot_set_notes.restype = None
    lib.studio_slot_take_channel_peak.argtypes = [
        c_vp,
        c_i32,
        ctypes.POINTER(c_f32),
        ctypes.POINTER(c_f32),
    ]
    lib.studio_slot_take_channel_peak.restype = None
    lib.studio_slot_take_audition_peak.argtypes = [
        c_vp,
        ctypes.POINTER(c_f32),
        ctypes.POINTER(c_f32),
    ]
    lib.studio_slot_take_audition_peak.restype = None
    lib.studio_biquad_cascade_f64.argtypes = [c_vp, c_i64, c_vp, c_i32]
    lib.studio_biquad_cascade_f64.restype = None
    lib.studio_compressor_env_f64.argtypes = [c_vp, c_vp, c_i64, c_f64, c_f64]
    lib.studio_compressor_env_f64.restype = None


def _fn_addr(lib: ctypes.CDLL, name: str) -> ctypes.c_void_p:
    return ctypes.c_void_p(ctypes.cast(getattr(lib, name), ctypes.c_void_p).value)


def find_pipe_player_command(
    rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = 2,
    latency_ms: int = DEFAULT_LATENCY_MS,
) -> list[str] | None:
    fields = {
        "rate": int(rate),
        "channels": int(channels),
        "latency_ms": max(1, int(latency_ms)),
        "latency_bytes": max(1, int(latency_ms) * int(rate) * 4 * int(channels) // 1000),
        "latency_us": max(1000, int(latency_ms) * 1000),
    }
    for name, template in PLAYERS.items():
        if shutil.which(name):
            return [part.format(**fields) for part in template]
    return None


def midi_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((float(midi) - 69.0) / 12.0))


def db_to_linear(db: float) -> float:
    if db <= -96.0:
        return 0.0
    return float(10.0 ** (float(db) / 20.0))


class _SlotAllocation:
    """Owns a C `studio_slot_state*` plus every NumPy/ctypes backing buffer it references."""

    def __init__(self, lib: ctypes.CDLL, sample_rate: int) -> None:
        self._lib = lib
        self.ptr = lib.studio_slot_new(int(sample_rate))
        if not self.ptr:
            raise LiveAudioError("studio_slot_new returned NULL")
        self._pinned: list[Any] = []
        self.channel_keys: list[str] = []

    def pin(self, obj: Any) -> None:
        self._pinned.append(obj)

    def free(self) -> None:
        if self.ptr:
            self._lib.studio_slot_free(self.ptr)
            self.ptr = None
        self._pinned.clear()


class LiveAudioEngine:
    """Super Studio zero-GIL stereo playback, auditioning, and metering engine over Gestate `host.c`."""

    def __init__(
        self,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        fade_ms: int = DEFAULT_FADE_MS,
        fade_in: bool = True,
        enable_meters: bool = True,
        enable_bands: bool = True,
    ) -> None:
        self.lib = load_audio_library()
        self.sample_rate = int(sample_rate)
        self.channels = 2
        self.control = StudioControlBlock()
        self.lib.studio_control_init(ctypes.byref(self.control))

        fade_frames = max(1, int(self.sample_rate * fade_ms / 1000))
        self._host = self.lib.gestate_host_new(
            self.channels,
            fade_frames,
            ctypes.byref(self.control),
        )
        if not self._host:
            raise LiveAudioError("gestate_host_new returned NULL")
        self.control.rec_host = ctypes.c_void_p(self._host)
        self.control.rec_last_host_frame = ctypes.c_int64(-1)

        if not fade_in:
            self.lib.gestate_host_set_gain(self._host, 1.0)
        if enable_meters:
            self.lib.gestate_host_watch_peak(self._host, 1)
        if enable_bands:
            self.lib.gestate_host_watch_bands(self._host, 1, self.sample_rate)

        self._render_addr = _fn_addr(self.lib, "studio_render_block_f32")
        self._mix_addr = _fn_addr(self.lib, "studio_render_block_mix_f32")

        self._current_slot = _SlotAllocation(self.lib, self.sample_rate)
        self._retired_slots: list[tuple[_SlotAllocation, int]] = []
        self._channel_index: dict[str, int] = {}
        self._pending_seek_frame: int | None = None
        self._pending_seek_base_pos: int = 0
        self._pending_seek_deadline: float = 0.0
        self._audition_pcm_keepalive: deque[np.ndarray] = deque(maxlen=256)
        self.lib.gestate_host_install(
            self._host, self._render_addr, self._mix_addr, self._current_slot.ptr
        )

        self._backend: str = "headless"
        self._device_open: bool = False
        self._pipe_proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._closed: bool = False
        self._tuning: Any | None = None

        # Lock-free C stereo PCM capture ring state (`SPEC-038`)
        self._rec_lock = threading.Lock()
        self._rec_np: np.ndarray | None = None
        self._rec_wav: wave.Wave_write | None = None
        self._rec_path: Path | None = None
        self._rec_frames_written: int = 0
        self._rec_stop_ev = threading.Event()
        self._rec_thread: threading.Thread | None = None

        # Lock-free 4096-frame stereo master analyzer ring (`SPEC-095` / `WRK-105`)
        self._ana_np = np.zeros((_ANA_RING_CAP, 2), dtype=np.float32)
        self._ana_read: int = 0
        self._ana_tracker = LiveSpectrumLufsTracker(self.sample_rate)
        self._ana_tracker._native_lib = self.lib
        self.control.ana_buf = ctypes.c_void_p(self._ana_np.ctypes.data)
        self.control.ana_cap = ctypes.c_uint32(_ANA_RING_CAP)
        self.control.ana_write = ctypes.c_uint32(0)
        self.control.ana_last_host_frame = ctypes.c_int64(-1)

    def __enter__(self) -> "LiveAudioEngine":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def has_alsa_device(self) -> bool:
        return bool(self.lib.gestate_host_has_device())

    # --- Output lifecycle (ALSA -> pipe -> graceful headless fallback) ---

    def start_output(
        self,
        *,
        device: str = "default",
        latency_ms: int = DEFAULT_LATENCY_MS,
        block_frames: int = DEFAULT_BLOCK_FRAMES,
        prefer_pipe: bool = False,
    ) -> str:
        """Start background zero-GIL C audio output thread. Never crashes if no card exists."""
        if self._closed or self._thread is not None:
            return self._backend

        if not prefer_pipe and self.has_alsa_device:
            rc = int(
                self.lib.gestate_host_open(
                    self._host,
                    device.encode("utf-8"),
                    self.sample_rate,
                    max(1, int(latency_ms)) * 1000,
                )
            )
            if rc == 0:
                self._device_open = True
                self._backend = f"alsa:{device}"
                self._thread = threading.Thread(
                    target=self._run_alsa_loop,
                    args=(int(block_frames),),
                    name="super-studio-audio-alsa",
                    daemon=True,
                )
                self._thread.start()
                return self._backend

        cmd = find_pipe_player_command(self.sample_rate, self.channels, latency_ms)
        if cmd is not None:
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                assert proc.stdin is not None
                self._pipe_proc = proc
                self._backend = f"pipe:{cmd[0]}"
                fd = proc.stdin.fileno()
                self._thread = threading.Thread(
                    target=self._run_pipe_loop,
                    args=(fd, int(block_frames)),
                    name="super-studio-audio-pipe",
                    daemon=True,
                )
                self._thread.start()
                return self._backend
            except OSError:
                self._pipe_proc = None

        self._backend = "headless"
        return self._backend

    def _run_alsa_loop(self, block: int) -> None:
        scratch = (ctypes.c_float * (block * self.channels))()
        self.lib.gestate_host_run_device(self._host, scratch, block, 0)

    def _run_pipe_loop(self, fd: int, block: int) -> None:
        scratch = (ctypes.c_float * (block * self.channels))()
        self.lib.gestate_host_run(self._host, fd, scratch, block, 0)

    # --- Publishing stems & scheduled phrases (40 ms click-free crossfade!) ---

    def _gc_retired_slots(self) -> None:
        if self._closed or self.fading or len(self._retired_slots) <= 2:
            return
        cur_frames = int(self.lib.gestate_host_frames(self._host))
        keep: list[tuple[_SlotAllocation, int]] = []
        candidates = self._retired_slots[:-2]
        tail = self._retired_slots[-2:]
        for s, retired_at in candidates:
            # Never free a slot until at least one fill() block has completed after retirement (`BUG-036`)
            if cur_frames > retired_at:
                s.free()
            else:
                keep.append((s, retired_at))
        self._retired_slots = keep + tail

    def publish_scene(
        self,
        *,
        channels: Sequence[dict[str, Any]] = (),
        notes: Sequence[dict[str, Any]] = (),
        bpm: float = 120.0,
        start_frame: int | None = None,
    ) -> dict[str, int]:
        """Prepare a new stereo slot off-thread and publish atomically at the next block boundary.

        Each item in `channels` accepts:
          - `key`: logical channel key (e.g. `"piano"`, `"vocal"`)
          - `audio`: stereo or mono float32 ndarray (at `self.sample_rate`)
          - `offset_frames`: optional int frame offset on timeline (default `0`)
          - `gain_db`: optional initial channel gain in dB (default `0.0`)
          - `pan`: optional initial pan `[-1, +1]` (default `0.0`)
          - `muted`: optional bool
          - `solo`: optional bool
          - `auto_gain`: optional 1D float32 per-frame linear gain automation curve
          - `auto_pan`: optional 1D float32 per-frame pan offset automation curve

        Each item in `notes` accepts `{start_beat, duration_beats, pitch, velocity?}`.
        """
        slot = _SlotAllocation(self.lib, self.sample_rate)
        ch_map: dict[str, int] = {}

        for idx, ch in enumerate(channels[:STUDIO_MAX_CHANNELS]):
            key = str(ch.get("key", f"ch_{idx}"))
            arr = np.ascontiguousarray(ensure_stereo_f32(ch["audio"]), dtype=np.float32)
            slot.pin(arr)
            frames = int(arr.shape[0])
            offset = int(ch.get("offset_frames", 0))

            ag_ptr = ctypes.c_void_p(0)
            ap_ptr = ctypes.c_void_p(0)
            auto_len = 0
            if ch.get("auto_gain") is not None:
                ag = np.ascontiguousarray(ch["auto_gain"], dtype=np.float32).reshape(-1)
                slot.pin(ag)
                ag_ptr = ctypes.c_void_p(ag.ctypes.data)
                auto_len = max(auto_len, int(ag.shape[0]))
            if ch.get("auto_pan") is not None:
                ap = np.ascontiguousarray(ch["auto_pan"], dtype=np.float32).reshape(-1)
                slot.pin(ap)
                ap_ptr = ctypes.c_void_p(ap.ctypes.data)
                auto_len = max(auto_len, int(ap.shape[0]))

            self.lib.studio_slot_set_channel(
                slot.ptr,
                idx,
                ctypes.c_void_p(arr.ctypes.data),
                frames,
                offset,
                ag_ptr,
                ap_ptr,
                auto_len,
            )
            ch_map[key] = idx
            slot.channel_keys.append(key)

            self.control.ch_gain[idx] = db_to_linear(float(ch.get("gain_db", 0.0)))
            self.control.ch_pan[idx] = max(-1.0, min(1.0, float(ch.get("pan", 0.0))))
            self.control.ch_mute[idx] = 1 if ch.get("muted", False) else 0
            self.control.ch_solo[idx] = 1 if ch.get("solo", False) else 0

        # Clear unused channel slots so stale `solo`/`mute` flags from larger earlier scenes
        # never silence a newly published smaller Track or Score scene (`BUG-043`)!
        for idx in range(len(channels[:STUDIO_MAX_CHANNELS]), STUDIO_MAX_CHANNELS):
            self.control.ch_gain[idx] = 1.0
            self.control.ch_pan[idx] = 0.0
            self.control.ch_mute[idx] = 0
            self.control.ch_solo[idx] = 0

        self._refresh_any_solo()

        if notes:
            sec_per_beat = 60.0 / max(30.0, min(260.0, float(bpm)))
            ev_arr = (StudioNoteEvent * len(notes))()
            for i, nt in enumerate(notes):
                st_f = max(0, int(round(float(nt.get("start_beat", 0.0)) * sec_per_beat * self.sample_rate)))
                dur_f = max(
                    128,
                    int(round(float(nt.get("duration_beats", 0.5)) * sec_per_beat * self.sample_rate)),
                )
                vel = float(nt.get("velocity", 0.8))
                if vel > 1.0:
                    vel = min(1.0, vel / 127.0)
                ev_arr[i] = StudioNoteEvent(
                    start_frame=st_f,
                    end_frame=st_f + dur_f,
                    freq_hz=self._pitch_to_hz(float(nt.get("pitch", 60.0))),
                    velocity=max(0.05, min(1.0, vel)),
                )
            slot.pin(ev_arr)
            self.lib.studio_slot_set_notes(slot.ptr, ctypes.byref(ev_arr), len(notes))

        # Preserve timeline frame position across hot-swap unless explicit start_frame passed
        # On live audio backends, wait briefly if a 40 ms crossfade is still finishing so we never
        # overwrite `h->leaving` mid-ramp and produce a click (`BUG-041`).
        if self._backend != "headless" and self.fading:
            deadline = time.monotonic() + 0.055
            while self.fading and time.monotonic() < deadline:
                time.sleep(0.004)
        cur_pos = self.position if start_frame is None else max(0, int(start_frame))
        ctypes.c_int64.from_address(slot.ptr).value = cur_pos

        cur_host_frames = int(self.lib.gestate_host_frames(self._host))
        self._retired_slots.append((self._current_slot, cur_host_frames))
        self._current_slot = slot
        self._channel_index = ch_map
        self.lib.gestate_host_publish(self._host, self._render_addr, self._mix_addr, slot.ptr)
        self._gc_retired_slots()
        return ch_map

    # --- Tactile real-time control writes (zero rebuild, < 10 ms!) ---

    def _refresh_any_solo(self) -> None:
        self.control.any_solo = 1 if any(self.control.ch_solo[i] for i in range(STUDIO_MAX_CHANNELS)) else 0

    def set_master_gain_db(self, db: float) -> None:
        self.control.master_gain = db_to_linear(db)

    def set_master_dynamics(self, modules: Sequence[dict[str, Any]] | None) -> None:
        """Configure lock-free live Master Bus compressor + true-ceiling limiter (`BUG-124`)."""
        import math as _m
        comp_mod: dict[str, Any] | None = None
        lim_mod: dict[str, Any] | None = None
        for mod in modules or ():
            if not isinstance(mod, dict) or not bool(mod.get("enabled", True)):
                continue
            mt = str(mod.get("type", "")).strip().lower()
            if mt == "comp" and not mod.get("sidechain_channel_key") and not mod.get("sidechain_node_id"):
                comp_mod = mod
            elif mt == "limiter":
                lim_mod = mod
        if comp_mod is not None:
            sr = float(max(8000, self.sample_rate))
            thresh = max(-48.0, min(0.0, float(comp_mod.get("threshold_db", -12.0))))
            ratio = max(1.0, min(20.0, float(comp_mod.get("ratio", 2.0))))
            atk_ms = max(0.5, min(250.0, float(comp_mod.get("attack_ms", 15.0))))
            rel_ms = max(5.0, min(1500.0, float(comp_mod.get("release_ms", 120.0))))
            mk_raw = comp_mod.get("makeup_db")
            mk_db = max(-12.0, min(12.0, float(mk_raw))) if mk_raw is not None else 0.0
            self.control.m_comp_thresh_db = thresh
            self.control.m_comp_ratio = ratio
            self.control.m_comp_atk_coeff = _m.exp(-1.0 / (atk_ms * 0.001 * sr))
            self.control.m_comp_rel_coeff = _m.exp(-1.0 / (rel_ms * 0.001 * sr))
            self.control.m_comp_makeup_lin = db_to_linear(mk_db)
            self.control.m_comp_enabled = 1 if ratio > 1.01 else 0
        else:
            self.control.m_comp_enabled = 0
        if lim_mod is not None:
            ceil_db = max(-24.0, min(0.0, float(lim_mod.get("ceiling_db", -1.0))))
            self.control.m_lim_ceil = db_to_linear(ceil_db)
            self.control.m_lim_enabled = 1
        else:
            self.control.m_lim_enabled = 0

    @property
    def monitor_mono(self) -> bool:
        return bool(self.control.mon_mono)

    @property
    def monitor_laptop(self) -> bool:
        return bool(self.control.mon_laptop)

    def set_monitor_mode(
        self,
        *,
        mono: bool | None = None,
        laptop: bool | None = None,
    ) -> tuple[bool, bool]:
        """Toggle non-destructive live monitoring `Mono` and/or `Laptop Sim` (`SPEC-045`)."""
        if mono is not None:
            self.control.mon_mono = 1 if mono else 0
        if laptop is not None:
            self.control.mon_laptop = 1 if laptop else 0
        return bool(self.control.mon_mono), bool(self.control.mon_laptop)

    def set_channel_gain_db(self, key_or_idx: str | int, db: float) -> None:
        idx = self._resolve_ch(key_or_idx)
        if idx is not None:
            self.control.ch_gain[idx] = db_to_linear(db)

    def set_channel_pan(self, key_or_idx: str | int, pan: float) -> None:
        idx = self._resolve_ch(key_or_idx)
        if idx is not None:
            self.control.ch_pan[idx] = max(-1.0, min(1.0, float(pan)))

    def set_channel_mute(self, key_or_idx: str | int, muted: bool) -> None:
        idx = self._resolve_ch(key_or_idx)
        if idx is not None:
            self.control.ch_mute[idx] = 1 if muted else 0

    def set_channel_solo(self, key_or_idx: str | int, solo: bool) -> None:
        idx = self._resolve_ch(key_or_idx)
        if idx is not None:
            self.control.ch_solo[idx] = 1 if solo else 0
            self._refresh_any_solo()

    def _resolve_ch(self, key_or_idx: str | int) -> int | None:
        if isinstance(key_or_idx, int):
            return key_or_idx if 0 <= key_or_idx < STUDIO_MAX_CHANNELS else None
        return self._channel_index.get(str(key_or_idx))

    def set_tuning(self, tuning: Any | None) -> None:
        """Set optional active `TuningTable` for live built-in synth & MIDI audition (`SPEC-069`)."""
        self._tuning = tuning if (tuning is not None and not getattr(tuning, "is_12tet", True)) else None

    def _pitch_to_hz(self, midi_pitch: float) -> float:
        if self._tuning is not None:
            return float(self._tuning.midi_to_hz(float(midi_pitch)))
        return midi_to_hz(midi_pitch)

    def audition_note(
        self,
        midi_pitch: float,
        *,
        velocity: float = 0.8,
        duration_sec: float = 0.35,
    ) -> None:
        """Trigger an instant lock-free audition note (works even while transport is held!)."""
        if self._closed:
            return
        vel = float(velocity)
        if vel > 1.0:
            vel = min(1.0, vel / 127.0)
        self.lib.studio_control_push_audition(
            ctypes.byref(self.control),
            self._pitch_to_hz(midi_pitch),
            max(0.05, min(1.0, vel)),
            max(0.03, float(duration_sec)),
        )

    def audition_note_on(self, midi_pitch: float, *, velocity: float = 0.85) -> None:
        """Trigger a sustained lock-free MIDI Note-On until `audition_note_off(midi_pitch)` (`SPEC-049`)."""
        if self._closed:
            return
        vel = float(velocity)
        if vel > 1.0:
            vel = min(1.0, vel / 127.0)
        self.lib.studio_control_push_audition(
            ctypes.byref(self.control),
            self._pitch_to_hz(midi_pitch),
            max(0.05, min(1.0, vel)),
            -1.0,
        )

    def audition_note_off(self, midi_pitch: float) -> None:
        """Release any sustained audition voice matching `midi_pitch` with click-free 80 ms fade (`SPEC-049`)."""
        if self._closed:
            return
        self.lib.studio_control_push_audition(
            ctypes.byref(self.control),
            self._pitch_to_hz(midi_pitch),
            0.0,
            0.0,
        )

    def audition_sample(
        self,
        audio: np.ndarray,
        *,
        gain: float = 0.9,
        pitch: int = -1,
    ) -> None:
        """Trigger a zero-GIL polyphonic stereo float32 PCM sample in C (live Revolver WASM MIDI preview)."""
        if self._closed:
            return
        arr = np.ascontiguousarray(ensure_stereo_f32(audio), dtype=np.float32)
        if arr.shape[0] <= 0:
            return
        self._audition_pcm_keepalive.append(arr)
        self.lib.studio_control_push_sample(
            ctypes.byref(self.control),
            arr.ctypes.data,
            int(arr.shape[0]),
            float(max(0.01, min(2.0, gain))),
            int(pitch),
            0,
        )

    def audition_sample_off(self, pitch: int) -> None:
        """Smoothly release any active live sample audition voices matching `pitch` (80 ms fade)."""
        if self._closed:
            return
        self.lib.studio_control_push_sample(
            ctypes.byref(self.control),
            0,
            0,
            0.0,
            int(pitch),
            1,
        )

    # --- Transport & Metering (delegated directly to Gestate host.c) ---

    def set_transport_gates(self, *, mix_enabled: bool, notes_enabled: bool) -> None:
        """Gate stem playback and scheduled phrase notes in C (`< 1 us`) without dropping a warm scene (`BUG-038`)."""
        if self._closed:
            return
        self.control.mix_enabled = 1 if mix_enabled else 0
        self.control.notes_enabled = 1 if notes_enabled else 0

    @property
    def playing(self) -> bool:
        return False if self._closed else bool(self.lib.gestate_host_is_playing(self._host))

    @playing.setter
    def playing(self, on: bool) -> None:
        if not self._closed:
            self.lib.gestate_host_playing(self._host, 1 if on else 0)

    @property
    def advancing(self) -> bool:
        return False if self._closed else bool(self.lib.gestate_host_is_advancing(self._host))

    @advancing.setter
    def advancing(self, on: bool) -> None:
        if not self._closed:
            self.lib.gestate_host_advancing(self._host, 1 if on else 0)
            if on and self._pending_seek_frame is not None:
                # Re-apply any pending seek so C `h->held` never clobbers it (`BUG-140`).
                self.lib.gestate_host_seek(self._host, self._pending_seek_frame)

    @property
    def position(self) -> int:
        if self._closed:
            return 0
        c_pos = int(self.lib.gestate_host_position(self._host))
        pend = self._pending_seek_frame
        if pend is not None:
            now = time.monotonic()
            if (
                abs(c_pos - pend) <= 8192
                or (c_pos != self._pending_seek_base_pos and c_pos >= pend)
                or now >= self._pending_seek_deadline
            ):
                self._pending_seek_frame = None
                return c_pos
            return pend
        return c_pos

    @property
    def position_sec(self) -> float:
        return self.position / float(self.sample_rate)

    @property
    def fading(self) -> bool:
        return False if self._closed else bool(self.lib.gestate_host_fading(self._host))

    @property
    def underruns(self) -> int:
        return 0 if self._closed else int(self.lib.gestate_host_dry(self._host))

    @property
    def worst_block_us(self) -> int:
        return 0 if self._closed else int(self.lib.gestate_host_worst_us(self._host))

    def seek(self, frame: int) -> None:
        if not self._closed:
            target = max(0, int(frame))
            cur_c = int(self.lib.gestate_host_position(self._host))
            self.lib.gestate_host_seek(self._host, target)
            if target != cur_c:
                self._pending_seek_frame = target
                self._pending_seek_base_pos = cur_c
                self._pending_seek_deadline = time.monotonic() + 0.25
            else:
                self._pending_seek_frame = None

    def seek_sec(self, sec: float) -> None:
        self.seek(int(round(max(0.0, float(sec)) * self.sample_rate)))

    def set_loop(self, start_frame: int | None, end_frame: int | None) -> None:
        if not self._closed:
            self.lib.gestate_host_loop(
                self._host, int(start_frame or 0), int(end_frame or 0)
            )

    def reset_lufs(self) -> None:
        """Reset integrated & short-term live LUFS measurement cleanly (`SPEC-095`)."""
        self._ana_tracker.reset_integrated()

    def _poll_analyzer_ring(self) -> None:
        if self._closed or self._ana_np is None:
            return
        w = int(self.control.ana_write)
        r = int(self._ana_read)
        avail = (w - r) & 0xFFFFFFFF
        if avail == 0:
            self._ana_tracker.ingest(None, None)
            return
        cap = _ANA_RING_CAP
        if avail > cap:
            r = (w - cap) & 0xFFFFFFFF
            avail = cap
        # Extract newly written stereo frames
        r0 = r % cap
        if r0 + avail <= cap:
            new_seg = self._ana_np[r0 : r0 + avail].copy()
        else:
            p1 = cap - r0
            new_seg = np.concatenate((self._ana_np[r0:], self._ana_np[: avail - p1]), axis=0)
        self._ana_read = w
        # Extract latest 2048-frame FFT window ending at `w`
        w0 = (w - _FFT_SIZE) % cap
        if w0 + _FFT_SIZE <= cap:
            win_seg = self._ana_np[w0 : w0 + _FFT_SIZE].copy()
        else:
            p1 = cap - w0
            win_seg = np.concatenate((self._ana_np[w0:], self._ana_np[: _FFT_SIZE - p1]), axis=0)
        self._ana_tracker.ingest(new_seg, win_seg)

    def poll_meters(self) -> dict[str, Any]:
        """Lock-free 30 Hz meter snapshot for Gesso `patch_overlay`."""
        if self._closed:
            return {
                "position_frames": 0,
                "position_sec": 0.0,
                "master_peak": 0.0,
                "master_rms": 0.0,
                "bands": [0.0] * 8,
                "spectrum_db": [-60.0] * _SPECTRUM_NUM_BANDS,
                "spectrum_peak_db": [-60.0] * _SPECTRUM_NUM_BANDS,
                "lufs_momentary": -70.0,
                "lufs_short": -70.0,
                "lufs_integrated": -70.0,
                "peak_db": -96.0,
                "channel_peaks": {},
                "underruns": 0,
                "worst_us": 0,
            }
        self._poll_analyzer_ring()
        n_bands = int(self.lib.gestate_host_bands())
        bands = [float(self.lib.gestate_host_band(self._host, k)) for k in range(n_bands)]
        ch_peaks: dict[str, tuple[float, float]] = {}
        pl = ctypes.c_float(0.0)
        pr = ctypes.c_float(0.0)
        for key, idx in self._channel_index.items():
            self.lib.studio_slot_take_channel_peak(
                self._current_slot.ptr, idx, ctypes.byref(pl), ctypes.byref(pr)
            )
            ch_peaks[key] = (float(pl.value), float(pr.value))
        al = ctypes.c_float(0.0)
        ar = ctypes.c_float(0.0)
        self.lib.studio_slot_take_audition_peak(
            self._current_slot.ptr, ctypes.byref(al), ctypes.byref(ar)
        )
        aud_l, aud_r = float(al.value), float(ar.value)
        if aud_l > 0.0 or aud_r > 0.0:
            prev_l, prev_r = ch_peaks.get("preview", (0.0, 0.0))
            ch_peaks["preview"] = (max(prev_l, aud_l), max(prev_r, aud_r))
        return {
            "position_frames": self.position,
            "position_sec": self.position_sec,
            "master_peak": float(self.lib.gestate_host_peak(self._host)),
            "master_rms": float(self.lib.gestate_host_rms(self._host)),
            "audition_peak": (aud_l, aud_r),
            "bands": bands,
            "spectrum_db": list(self._ana_tracker.spectrum_db),
            "spectrum_peak_db": list(self._ana_tracker.spectrum_peak_db),
            "lufs_momentary": float(self._ana_tracker.lufs_momentary),
            "lufs_short": float(self._ana_tracker.lufs_short),
            "lufs_integrated": float(self._ana_tracker.lufs_integrated),
            "peak_db": float(self._ana_tracker.peak_db),
            "channel_peaks": ch_peaks,
            "underruns": self.underruns,
            "worst_us": int(self.lib.gestate_host_take_worst(self._host)),
        }

    # --- Headless deterministic rendering & tap verification ---

    def fill(self, frames: int, *, block_size: int = DEFAULT_BLOCK_FRAMES) -> np.ndarray:
        """Render `frames` stereo samples deterministically through `gestate_host_fill` (no sound card)."""
        total = max(0, int(frames))
        out = np.zeros((total, 2), dtype=np.float32)
        if self._closed or total == 0:
            return out
        pos = 0
        blk = max(1, int(block_size))
        while pos < total:
            want = min(blk, total - pos)
            chunk = np.zeros((want, 2), dtype=np.float32)
            self.lib.gestate_host_fill(
                self._host, ctypes.c_void_p(chunk.ctypes.data), want
            )
            out[pos : pos + want] = chunk
            pos += want
        return out

    def run_to_fd(self, fd: int, total_frames: int, *, block_size: int = DEFAULT_BLOCK_FRAMES) -> int:
        """Run `gestate_host_run` directly into a file descriptor (exercises `GESTATE_HOST_TAP`!)."""
        if self._closed:
            return 0
        scratch = (ctypes.c_float * (block_size * self.channels))()
        return int(
            self.lib.gestate_host_run(
                self._host, int(fd), scratch, int(block_size), int(total_frames)
            )
        )

    def read_tap(self) -> np.ndarray:
        """Read interleaved stereo float32 frames captured by `GESTATE_HOST_TAP`."""
        if self._closed:
            return np.zeros((0, 2), dtype=np.float32)
        n = int(self.lib.gestate_host_tap_frames(self._host))
        if n <= 0:
            return np.zeros((0, 2), dtype=np.float32)
        buf = np.zeros((n, 2), dtype=np.float32)
        got = int(
            self.lib.gestate_host_tap_read(self._host, ctypes.c_void_p(buf.ctypes.data), n)
        )
        return buf[:got]

    # --- Bit-Exact Lock-Free Stereo PCM Audio Capture (`SPEC-038`) ---

    @property
    def is_recording_audio(self) -> bool:
        return bool(self.control.rec_enabled)

    def start_recording(self, wav_path: str | Path, *, ring_frames: int = 262144) -> Path:
        """Arm lock-free C stereo PCM capture into a 48 kHz 16-bit WAV file (`SPEC-038`)."""
        if self._closed:
            raise LiveAudioError("Cannot start recording on closed LiveAudioEngine")
        self.stop_recording()
        out_p = Path(wav_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        cap = max(16384, int(ring_frames))
        ring = np.zeros((cap, 2), dtype=np.float32)
        wf = wave.open(str(out_p), "wb")
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(int(self.sample_rate))

        with self._rec_lock:
            self._rec_np = ring
            self._rec_wav = wf
            self._rec_path = out_p
            self._rec_frames_written = 0
            self._rec_stop_ev.clear()
            self.control.rec_enabled = 0
            self.control.rec_buf = ctypes.c_void_p(ring.ctypes.data)
            self.control.rec_cap = ctypes.c_uint32(cap)
            self.control.rec_write = ctypes.c_uint32(0)
            self.control.rec_read = ctypes.c_uint32(0)
            self.control.rec_last_host_frame = ctypes.c_int64(-1)
            self.control.rec_enabled = 1

        self._rec_thread = threading.Thread(
            target=self._rec_drain_loop,
            name="super-studio-audio-rec",
            daemon=True,
        )
        self._rec_thread.start()
        return out_p

    def drain_recording_ring(self) -> int:
        """Drain all available stereo frames from the C capture ring into the open WAV file."""
        with self._rec_lock:
            ring = self._rec_np
            wf = self._rec_wav
            if ring is None or wf is None:
                return 0
            cap = int(self.control.rec_cap)
            if cap <= 0:
                return 0
            w = int(self.control.rec_write)
            r = int(self.control.rec_read)
            avail = (w - r) & 0xFFFFFFFF
            if avail == 0:
                return 0
            if avail > cap:
                # Overrun guard: skip oldest overwritten frames cleanly
                r = (w - cap) & 0xFFFFFFFF
                avail = cap
            start = r % cap
            end = start + avail
            if end <= cap:
                chunk = ring[start:end]
            else:
                first = cap - start
                chunk = np.concatenate([ring[start:cap], ring[0 : avail - first]], axis=0)
            pcm16 = np.clip(chunk * 32767.0, -32768.0, 32767.0).astype("<i2")
            wf.writeframes(pcm16.tobytes())
            self._rec_frames_written += avail
            self.control.rec_read = ctypes.c_uint32((r + avail) & 0xFFFFFFFF)
            return avail

    def _rec_drain_loop(self) -> None:
        while not self._rec_stop_ev.is_set():
            try:
                self.drain_recording_ring()
            except Exception:
                pass
            self._rec_stop_ev.wait(0.03)

    def stop_recording(self) -> tuple[Path | None, float]:
        """Disarm C PCM capture, flush remaining frames, close WAV, and return `(path, duration_sec)`."""
        self.control.rec_enabled = 0
        self._rec_stop_ev.set()
        thr = self._rec_thread
        if thr is not None:
            thr.join(timeout=2.0)
            self._rec_thread = None
        # Final drain after audio callback stops writing
        time.sleep(0.01)
        try:
            self.drain_recording_ring()
        except Exception:
            pass
        with self._rec_lock:
            wf = self._rec_wav
            out_p = self._rec_path
            frames = self._rec_frames_written
            self._rec_wav = None
            self._rec_path = None
            self.control.rec_buf = ctypes.c_void_p(0)
            self.control.rec_cap = ctypes.c_uint32(0)
            self._rec_np = None
            self._rec_frames_written = 0
        if wf is not None:
            try:
                wf.close()
            except Exception:
                pass
        dur_sec = float(frames) / float(max(1, self.sample_rate))
        return out_p, dur_sec

    def close(self) -> None:
        if self._closed:
            return
        self.stop_recording()
        self._closed = True
        if self._host:
            self.lib.gestate_host_halt(self._host)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._pipe_proc is not None:
            try:
                if self._pipe_proc.stdin is not None:
                    self._pipe_proc.stdin.close()
                self._pipe_proc.wait(timeout=1.5)
            except Exception:
                self._pipe_proc.kill()
            self._pipe_proc = None
        if self._host:
            if self._device_open:
                self.lib.gestate_host_close_device(self._host)
                self._device_open = False
            self.lib.gestate_host_free(self._host)
            self._host = None
        self._current_slot.free()
        for s, _ in self._retired_slots:
            s.free()
        self._retired_slots.clear()
