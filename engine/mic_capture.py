"""Zero-dependency Linux PipeWire/ALSA Live Microphone Capture & Latency Trimmer (`SPEC-050` / `WRK-054`).

Uses `pw-record` (primary on PipeWire desktops, zero audio device lock contention with live playback)
with `arecord` ALSA fallback and an injectable `MockAudioInputBackend` for 100% deterministic offline
tests (latency trim, peak/RMS/clipping metering, micro-fades, and content-addressed WAV commits).
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import shutil
import subprocess
import threading
import time
from typing import Any

import numpy as np

from .audio_io import ensure_stereo_f32
from .store import AudioBlobStore

DEFAULT_MIC_SAMPLE_RATE = 48000
DEFAULT_MIC_BLOCK_FRAMES = 512
DEFAULT_MIC_LATENCY_MS = 45.0

_ARECORD_CARD_RE = re.compile(r"^card\s+(\d+):\s+([^\[]+)\[([^\]]+)\],\s+device\s+(\d+):\s+([^\[]+)")
_WPCTL_SOURCE_RE = re.compile(r"^\s*[│|]*\s*(\*?)\s*(\d+)\.\s+(.+?)(?:\s+\[vol:[^\]]+\])?\s*$")


@dataclass(frozen=True)
class AudioInputDevice:
    """One discovered Linux audio capture input device."""

    device_id: str  # "default", "pw:64", "hw:0,1", "mock:0"
    name: str
    backend: str = "pipewire"


@dataclass(frozen=True)
class MicMeterSnapshot:
    """Live input VU meter & capture status snapshot."""

    peak: float = 0.0
    rms: float = 0.0
    peak_dbfs: float = -96.0
    clipping: bool = False
    elapsed_sec: float = 0.0
    captured_frames: int = 0
    monitoring: bool = False
    recording: bool = False
    device_id: str = "default"
    last_error: str = ""


@dataclass(frozen=True)
class MicCommitResult:
    """Committed content-addressed microphone recording blob & audio stats."""

    audio_sha256: str
    wav_path: str
    sample_rate: int
    duration_sec: float
    frames: int
    trimmed_frames: int
    latency_ms: float
    peak_dbfs: float
    rms_dbfs: float


def _list_pipewire_audio_sources() -> list[AudioInputDevice]:
    """Parse PipeWire Audio `Sources:` from `wpctl status` (`BUG-060`: avoids ALSA `hw:` busy conflicts)."""
    if not shutil.which("wpctl"):
        return []
    try:
        out = subprocess.check_output(["wpctl", "status"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
    except Exception:
        return []
    in_audio = False
    in_sources = False
    found: list[AudioInputDevice] = []
    for raw_line in out.splitlines():
        line = raw_line.rstrip()
        if line.startswith("Audio"):
            in_audio = True
            in_sources = False
            continue
        if in_audio and line and not line[0].isspace() and not line.startswith("├") and not line.startswith("└") and not line.startswith("│"):
            # Reached Video / Settings section
            break
        if in_audio and "Sources:" in line:
            in_sources = True
            continue
        if in_sources and ("Filters:" in line or "Streams:" in line or "Sinks:" in line or "Devices:" in line):
            in_sources = False
            continue
        if in_sources:
            m = _WPCTL_SOURCE_RE.match(line)
            if m:
                is_def, node_id, desc = m.groups()
                clean = desc.strip()
                if not clean:
                    continue
                tag = " (Default)" if is_def == "*" else ""
                found.append(AudioInputDevice(device_id=f"pw:{node_id}", name=f"{clean}{tag}", backend="pipewire"))
    return found


def list_audio_inputs() -> list[AudioInputDevice]:
    """List default PipeWire/ALSA mic plus discovered capture sources (PipeWire `wpctl` primary, `arecord -l` fallback)."""
    has_pw = shutil.which("pw-record") is not None
    primary_bk = "pipewire" if has_pw else "alsa"
    devices: list[AudioInputDevice] = [
        AudioInputDevice(
            device_id="default",
            name="Default Mic (PipeWire/ALSA)",
            backend=primary_bk,
        )
    ]
    pw_sources = _list_pipewire_audio_sources() if has_pw else []
    if pw_sources:
        devices.extend(pw_sources)
        return devices
    if shutil.which("arecord"):
        try:
            out = subprocess.check_output(["arecord", "-l"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
            for line in out.splitlines():
                m = _ARECORD_CARD_RE.match(line.strip())
                if not m:
                    continue
                card_n, _short, card_lbl, dev_n, dev_lbl = m.groups()
                dev_id = f"hw:{card_n},{dev_n}"
                label = f"{card_lbl.strip()} — {dev_lbl.strip()} ({dev_id})"
                devices.append(AudioInputDevice(device_id=dev_id, name=label, backend="alsa"))
        except Exception:
            pass
    return devices


class PipeWireAlsaInputBackend:
    """Streaming raw float32 48 kHz mono capture via `pw-record --raw` (primary) or `arecord` (ALSA fallback)."""

    def __init__(self, *, sample_rate: int = DEFAULT_MIC_SAMPLE_RATE, channels: int = 1) -> None:
        self.sample_rate = int(sample_rate)
        self.channels = max(1, min(2, int(channels)))
        self._proc: subprocess.Popen[bytes] | None = None
        self._fmt: str = "f32"
        self.last_error: str = ""

    def list_devices(self) -> list[AudioInputDevice]:
        return list_audio_inputs()

    def open(self, device_id: str = "default") -> None:
        self.close()
        self.last_error = ""
        dev = (device_id or "default").strip() or "default"
        has_pw = shutil.which("pw-record") is not None
        use_pw = has_pw and (dev == "default" or dev.startswith("pw:"))
        if use_pw:
            cmd = [
                "pw-record",
                "--raw",
                "--latency=20ms",
                "--format=f32",
                f"--rate={self.sample_rate}",
                f"--channels={self.channels}",
            ]
            if dev.startswith("pw:"):
                cmd.append(f"--target={dev[3:]}")
            cmd.append("-")
            self._fmt = "f32"
        elif shutil.which("arecord"):
            cmd = [
                "arecord",
                "-q",
                "-f",
                "S16_LE",
                "-r",
                str(self.sample_rate),
                "-c",
                str(self.channels),
                "-t",
                "raw",
            ]
            if dev != "default":
                cmd.extend(["-D", dev])
            cmd.append("-")
            self._fmt = "s16"
        else:
            raise RuntimeError("Neither `pw-record` nor `arecord` found for live microphone capture")

        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

    def read_block(self, frames: int = DEFAULT_MIC_BLOCK_FRAMES) -> np.ndarray | None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return None
        bytes_per_sample = 4 if self._fmt == "f32" else 2
        n_bytes = int(frames) * self.channels * bytes_per_sample
        raw = proc.stdout.read(n_bytes)
        if not raw:
            if proc.poll() is not None and not self.last_error:
                try:
                    err_s = (proc.stderr.read() if proc.stderr is not None else b"").decode("utf-8", "replace").strip()
                except Exception:
                    err_s = ""
                self.last_error = err_s or f"Capture process exited (rc={proc.returncode})"
            return None
        usable = (len(raw) // (self.channels * bytes_per_sample)) * (self.channels * bytes_per_sample)
        if usable <= 0:
            return None
        if self._fmt == "f32":
            arr = np.frombuffer(raw[:usable], dtype="<f4").copy()
        else:
            arr = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
        if self.channels > 1:
            arr = arr.reshape(-1, self.channels)
        return arr

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            for pipe in (proc.stdout, proc.stderr):
                try:
                    if pipe is not None:
                        pipe.close()
                except Exception:
                    pass


class MockAudioInputBackend:
    """Deterministic in-memory float32 PCM input stream for offline tests (`SPEC-050`)."""

    def __init__(
        self,
        *,
        sample_rate: int = DEFAULT_MIC_SAMPLE_RATE,
        devices: list[AudioInputDevice] | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self._devices = (
            list(devices)
            if devices is not None
            else [
                AudioInputDevice("default", "Mock Studio Condenser Mic", "mock"),
                AudioInputDevice("hw:0,1", "Mock Audio Interface In 1", "mock"),
            ]
        )
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._opened = False

    def list_devices(self) -> list[AudioInputDevice]:
        return list(self._devices)

    def open(self, device_id: str = "default") -> None:
        with self._lock:
            self._opened = True

    def push_pcm(self, audio: np.ndarray) -> None:
        arr = np.asarray(audio, dtype=np.float32).copy()
        if arr.size == 0:
            return
        with self._lock:
            self._chunks.append(arr)

    def read_block(self, frames: int = DEFAULT_MIC_BLOCK_FRAMES) -> np.ndarray | None:
        with self._lock:
            if not self._opened:
                return None
            if self._chunks:
                head = self._chunks[0]
                if head.shape[0] <= frames:
                    return self._chunks.pop(0)
                out = head[:frames].copy()
                self._chunks[0] = head[frames:]
                return out
        time.sleep(0.005)
        return np.zeros(0, dtype=np.float32)

    def close(self) -> None:
        with self._lock:
            self._opened = False


def apply_latency_trim_and_fades(
    pcm: np.ndarray,
    sample_rate: int,
    *,
    latency_ms: float = DEFAULT_MIC_LATENCY_MS,
    fade_in_ms: float = 8.0,
    fade_out_ms: float = 12.0,
) -> tuple[np.ndarray, int]:
    """Trim round-trip latency from the start of a recorded buffer and apply click-free micro-fades."""
    arr = np.asarray(pcm, dtype=np.float32)
    if arr.ndim == 2:
        n_frames = arr.shape[0]
    else:
        arr = arr.reshape(-1)
        n_frames = arr.shape[0]
    if n_frames == 0:
        return np.zeros((0, 2), dtype=np.float32), 0

    lat_ms = max(0.0, min(500.0, float(latency_ms)))
    trim = int(round(lat_ms * float(sample_rate) / 1000.0))
    if trim > 0 and n_frames > trim + 256:
        arr = arr[trim:]
    else:
        trim = 0

    stereo = ensure_stereo_f32(arr).copy()
    m = stereo.shape[0]
    fi = min(m // 2, int(round(max(0.0, float(fade_in_ms)) * float(sample_rate) / 1000.0)))
    if fi > 1:
        ramp_in = (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fi, dtype=np.float32)))).reshape(-1, 1)
        stereo[:fi] *= ramp_in
    fo = min(m // 2, int(round(max(0.0, float(fade_out_ms)) * float(sample_rate) / 1000.0)))
    if fo > 1:
        ramp_out = (0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fo, dtype=np.float32)))).reshape(-1, 1)
        stereo[m - fo :] *= ramp_out
    return np.clip(stereo, -1.0, 1.0).astype(np.float32), trim


class LiveMicRecorder:
    """Thread-safe live microphone monitor & recorder with latency compensation and WAV commit (`SPEC-050`)."""

    def __init__(
        self,
        *,
        backend: PipeWireAlsaInputBackend | MockAudioInputBackend | None = None,
        sample_rate: int = DEFAULT_MIC_SAMPLE_RATE,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self._backend: PipeWireAlsaInputBackend | MockAudioInputBackend = (
            backend if backend is not None else PipeWireAlsaInputBackend(sample_rate=self.sample_rate)
        )
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._monitoring: bool = False
        self._recording: bool = False
        self._device_id: str = "default"
        self._latency_ms: float = DEFAULT_MIC_LATENCY_MS
        self._rec_start_mono: float = 0.0
        self._chunks: list[np.ndarray] = []
        self._peak: float = 0.0
        self._rms: float = 0.0
        self._clipping: bool = False
        self._captured_frames: int = 0
        self._last_error: str = ""
        self._closed: bool = False

    def list_devices(self) -> list[AudioInputDevice]:
        try:
            return self._backend.list_devices()
        except Exception:
            return list_audio_inputs()

    @property
    def is_monitoring(self) -> bool:
        with self._lock:
            return self._monitoring

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def meter_snapshot(self) -> MicMeterSnapshot:
        with self._lock:
            pk = float(self._peak) if math.isfinite(self._peak) else 0.0
            rms = float(self._rms) if math.isfinite(self._rms) else 0.0
            dbfs = round(20.0 * math.log10(max(pk, 1e-5)), 1)
            elapsed = (time.monotonic() - self._rec_start_mono) if self._recording else 0.0
            err = self._last_error or str(getattr(self._backend, "last_error", "") or "")
            return MicMeterSnapshot(
                peak=pk,
                rms=rms,
                peak_dbfs=dbfs,
                clipping=bool(self._clipping),
                elapsed_sec=max(0.0, elapsed),
                captured_frames=int(self._captured_frames),
                monitoring=self._monitoring,
                recording=self._recording,
                device_id=self._device_id,
                last_error=err,
            )

    def _ensure_stream(self, device_id: str) -> None:
        if self._thread is not None and self._thread.is_alive() and self._device_id == device_id:
            return
        self._stop_stream()
        self._device_id = device_id or "default"
        self._backend.open(self._device_id)
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._capture_loop, name="super-studio-mic-in", daemon=True)
        self._thread.start()

    def _stop_stream(self) -> None:
        self._stop_ev.set()
        try:
            self._backend.close()
        except Exception:
            pass
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=0.5)
        self._thread = None
        with self._lock:
            self._peak = 0.0
            self._rms = 0.0
            self._clipping = False

    def start_monitor(self, device_id: str = "default") -> None:
        if self._closed:
            return
        self._ensure_stream(device_id)
        with self._lock:
            self._monitoring = True

    def stop_monitor(self) -> None:
        with self._lock:
            self._monitoring = False
            still_rec = self._recording
        if not still_rec:
            self._stop_stream()

    def start_recording(self, *, device_id: str = "default", latency_ms: float = DEFAULT_MIC_LATENCY_MS) -> None:
        if self._closed:
            return
        with self._lock:
            self._chunks.clear()
            self._captured_frames = 0
            self._last_error = ""
            self._latency_ms = max(0.0, min(500.0, float(latency_ms)))
            self._rec_start_mono = time.monotonic()
            self._recording = True
        self._ensure_stream(device_id)

    def stop_recording_and_commit(self, blob_store: AudioBlobStore) -> MicCommitResult | None:
        with self._lock:
            self._recording = False
            keep_mon = self._monitoring
            lat_ms = float(self._latency_ms)
            chunks = list(self._chunks)
            self._chunks.clear()
        if not keep_mon:
            self._stop_stream()

        if not chunks:
            return None
        pcm = np.concatenate(chunks, axis=0)
        if pcm.size == 0:
            return None

        stereo, trimmed = apply_latency_trim_and_fades(pcm, self.sample_rate, latency_ms=lat_ms)
        if stereo.shape[0] == 0:
            return None

        sha, wav_path = blob_store.put_audio(stereo, self.sample_rate)
        pk = float(np.max(np.abs(stereo)))
        rms = float(np.sqrt(np.mean(stereo * stereo) + 1e-12))
        dur_sec = round(float(stereo.shape[0]) / float(self.sample_rate), 4)
        return MicCommitResult(
            audio_sha256=sha,
            wav_path=str(wav_path),
            sample_rate=self.sample_rate,
            duration_sec=dur_sec,
            frames=int(stereo.shape[0]),
            trimmed_frames=int(trimmed),
            latency_ms=lat_ms,
            peak_dbfs=round(20.0 * math.log10(max(pk, 1e-6)), 2),
            rms_dbfs=round(20.0 * math.log10(max(rms, 1e-6)), 2),
        )

    def _capture_loop(self) -> None:
        while not self._stop_ev.is_set():
            try:
                blk = self._backend.read_block(DEFAULT_MIC_BLOCK_FRAMES)
            except Exception:
                time.sleep(0.02)
                continue
            if blk is None:
                time.sleep(0.01)
                continue
            if blk.size == 0:
                continue
            if not np.all(np.isfinite(blk)):
                blk = np.nan_to_num(blk, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
            pk = float(np.max(np.abs(blk)))
            rms = float(np.sqrt(np.mean(blk * blk) + 1e-12))
            if not math.isfinite(pk):
                pk = 0.0
            if not math.isfinite(rms):
                rms = 0.0
            with self._lock:
                # Smooth release decay on peak meter so UI reads cleanly at 30 Hz
                prev_pk = self._peak if math.isfinite(self._peak) else 0.0
                prev_rms = self._rms if math.isfinite(self._rms) else 0.0
                self._peak = max(pk, prev_pk * 0.82)
                self._rms = 0.35 * rms + 0.65 * prev_rms
                self._clipping = pk >= 0.98 or self._peak >= 0.98
                if self._recording:
                    self._chunks.append(blk.copy())
                    self._captured_frames += int(blk.shape[0])

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self._monitoring = False
            self._recording = False
            self._chunks.clear()
        self._stop_stream()
