"""Built-in YouTube 1080p Video & Bit-Exact 48 kHz Audio Session Recorder (`SPEC-038` / `WRK-044`).

Architecture:
  1. During live composition (Recording ON):
     - Zero frame-drop / zero CPU contention: outbound Gesso NDJSON messages (`scene_update`,
       `overlay_patch`, `toast`) and mouse cursor / click coordinates are logged asynchronously
       with monotonic timestamps into `<project>/recordings/<stem>.events.jsonl`.
     - Simultaneously, `LiveAudioEngine.start_recording()` taps bit-exact 48 kHz stereo PCM
       straight from Super Studio's native C audio callback (`studio_audio_slots.c`) into
       `<project>/recordings/<stem>.wav`.
  2. On Stop (MP4 Export):
     - Replays the logged UI & cursor stream through `gesso_watch --headless-driver` (Vulkan GPU
       ~68 fps with automatic software fallback) + smart unchanged-frame PNG caching + vector
       cursor arrow & click ripple overlay (`z_layer=99`), piping straight into `ffmpeg` to emit
       a crisp YouTube-ready `1920x1080` 30 fps H.264 + 320 kbps 48 kHz stereo AAC `.mp4`.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Mapping, Sequence
import wave


def _find_gesso_watch_binary() -> Path:
    candidates: list[Path] = []
    env_gesso = os.environ.get("SUPER_STUDIO_GESSO_DIR", "").strip()
    if env_gesso:
        p = Path(env_gesso).expanduser()
        candidates.extend([p / "python", p])
    candidates.extend([
        Path(__file__).resolve().parents[2] / "gesso" / "python",
        Path.home() / "gesso" / "python",
    ])
    for candidate in candidates:
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    from gesso.live import find_watch_binary  # type: ignore

    return Path(find_watch_binary())


def _build_cursor_overlay_msg(
    x: float,
    y: float,
    *,
    click_age: float | None = None,
) -> dict[str, Any]:
    """Build a crisp vector mouse pointer + optional click ripple `patch_overlay` (`z_layer=99`)."""
    import math

    cmds: list[dict[str, Any]] = []
    if click_age is not None and 0.0 <= click_age <= 0.26:
        u = click_age / 0.26
        r = 6.0 + u * 22.0
        alpha = max(0, min(255, int(round((1.0 - u) * 220))))
        pts = [
            [round(x + r * math.cos(k * math.tau / 20.0), 1), round(y + r * math.sin(k * math.tau / 20.0), 1)]
            for k in range(21)
        ]
        cmds.append({
            "type": "vector_path",
            "points": pts,
            "closed": True,
            "fill": "#00000000",
            "stroke": f"#38BDF8{alpha:02X}",
            "stroke_width": 2.4,
            "dash": [],
        })

    # Crisp vector arrow cursor (dark outline + bright white fill in Gesso `vector_path` schema)
    arrow = [
        [round(x, 1), round(y, 1)],
        [round(x, 1), round(y + 18.5, 1)],
        [round(x + 4.6, 1), round(y + 14.2, 1)],
        [round(x + 8.1, 1), round(y + 21.4, 1)],
        [round(x + 10.9, 1), round(y + 20.0, 1)],
        [round(x + 7.4, 1), round(y + 12.9, 1)],
        [round(x + 13.4, 1), round(y + 12.9, 1)],
    ]
    cmds.append({
        "type": "vector_path",
        "points": arrow,
        "closed": True,
        "fill": "#F8FAFCFF",
        "stroke": "#0F172AFF",
        "stroke_width": 1.8,
        "dash": [],
    })
    return {
        "type": "patch_overlay",
        "layer": "rec_cursor",
        "z_layer": 99,
        "space": "screen",
        "commands": cmds,
    }


def _detect_scene_logical_bounds(events: Sequence[Mapping[str, Any]]) -> tuple[int, int] | None:
    """Infer logical `(vw, vh)` from the first `scene_update` so HiDPI physical-vp logs export full-screen."""
    for ev in events:
        if ev.get("type") != "msgs":
            continue
        for m in ev.get("msgs") or ():
            if not isinstance(m, Mapping) or m.get("type") != "scene_update":
                continue
            doc = m.get("doc")
            if not isinstance(doc, Mapping):
                continue
            max_x = 0.0
            max_y = 0.0
            for c in doc.get("screen_commands") or ():
                if not isinstance(c, Mapping):
                    continue
                ct = c.get("type")
                if ct in ("rounded_rect", "rect", "linear_gradient_rect"):
                    x = float(c.get("x", 0.0) or 0.0)
                    y = float(c.get("y", 0.0) or 0.0)
                    w = float(c.get("w", 0.0) or 0.0)
                    h = float(c.get("h", 0.0) or 0.0)
                    # Topbar spans `x=6 .. vw-6`; command bar spans bottom `vh-38 .. vh-4`
                    if w > 400.0 and x <= 12.0 and y <= 10.0:
                        max_x = max(max_x, x + w + x)
                    else:
                        max_x = max(max_x, x + w + 6.0)
                    if h > 20.0 and y > 200.0:
                        max_y = max(max_y, y + h + 4.0)
            for wobj in doc.get("widgets") or ():
                if not isinstance(wobj, Mapping):
                    continue
                r = wobj.get("rect")
                if isinstance(r, list) and len(r) == 4:
                    max_x = max(max_x, float(r[0]) + float(r[2]) + 14.0)
                    max_y = max(max_y, float(r[1]) + float(r[3]) + 10.0)
            if max_x >= 320.0 and max_y >= 240.0:
                # Round to even dimensions for clean H.264 / lanczos scaling
                bw = max(320, int(round(max_x / 2.0)) * 2)
                bh = max(240, int(round(max_y / 2.0)) * 2)
                return (bw, bh)
    return None


def _wav_duration_sec(wav_path: Path | None) -> float:
    if wav_path is None or not wav_path.is_file() or wav_path.stat().st_size < 48:
        return 0.0
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = max(1, wf.getframerate())
            return float(wf.getnframes()) / float(sr)
    except Exception:
        return 0.0


def _spawn_headless_driver(
    watch_bin: Path,
    width: int,
    height: int,
    *,
    software: bool,
) -> subprocess.Popen[str]:
    cmd = [
        str(watch_bin),
        "--headless-driver",
        "--width",
        str(int(width)),
        "--height",
        str(int(height)),
    ]
    if software:
        cmd.append("--software")
    env = os.environ.copy()
    env["WAYLAND_DISPLAY"] = ""
    env["DISPLAY"] = ""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
        env=env,
    )
    assert proc.stdout is not None
    ready_line = proc.stdout.readline()
    if not ready_line:
        err = proc.stderr.read() if proc.stderr is not None else ""
        proc.kill()
        raise RuntimeError(f"gesso_watch headless driver exited early: {err[:300]}")
    return proc


def export_recording_to_mp4(
    events_path: str | Path,
    wav_path: str | Path | None,
    mp4_path: str | Path,
    *,
    fps: int = 30,
    target_width: int = 1920,
    target_height: int = 1080,
    software: bool | None = None,
    mic_wav_path: str | Path | None = None,
    music_db: float = 0.0,
    mic_db: float = 0.0,
    on_progress: Callable[[float], None] | None = None,
) -> Path:
    """Assemble a recorded `.events.jsonl` + 48 kHz `.wav` into a YouTube-ready MP4 (`SPEC-038`)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("`ffmpeg` not found on PATH — install ffmpeg to export MP4 recordings")

    ev_p = Path(events_path)
    out_mp4 = Path(mp4_path)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    wav_p = Path(wav_path) if wav_path is not None else None
    mic_p = Path(mic_wav_path) if mic_wav_path is not None else None

    meta_w, meta_h = 1280, 780
    meta_fps = int(fps)
    meta_dur = 0.0
    events: list[dict[str, Any]] = []
    with ev_p.open("r", encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            etype = obj.get("type")
            if etype == "meta":
                meta_w = max(320, int(obj.get("width", meta_w)))
                meta_h = max(240, int(obj.get("height", meta_h)))
                meta_fps = max(10, min(60, int(obj.get("fps", meta_fps))))
            elif etype == "end":
                meta_dur = max(meta_dur, float(obj.get("duration", 0.0)))
            else:
                events.append(obj)
                meta_dur = max(meta_dur, float(obj.get("t", 0.0)))

    # Pick render resolution from the most recent explicit viewport in events (or meta),
    # and auto-correct legacy HiDPI recordings where physical pixels (`vp * ui_scale`) were logged (`BUG-048`).
    for ev in events:
        vp = ev.get("vp")
        if isinstance(vp, list) and len(vp) >= 2 and int(vp[0]) >= 320 and int(vp[1]) >= 240:
            meta_w, meta_h = int(vp[0]), int(vp[1])
            break
    drawn_bounds = _detect_scene_logical_bounds(events)
    if drawn_bounds is not None:
        dw, dh = drawn_bounds
        if meta_w > int(dw * 1.12) or meta_h > int(dh * 1.12):
            meta_w, meta_h = dw, dh

    eff_fps = int(fps or meta_fps or 30)
    wav_dur = _wav_duration_sec(wav_p)
    mic_dur = _wav_duration_sec(mic_p)
    duration = max(0.5, meta_dur, wav_dur, mic_dur)
    total_frames = max(1, int(round(duration * eff_fps)))

    watch_bin = _find_gesso_watch_binary()
    driver: subprocess.Popen[str] | None = None
    if software is None:
        try:
            driver = _spawn_headless_driver(watch_bin, meta_w, meta_h, software=False)
        except Exception:
            driver = _spawn_headless_driver(watch_bin, meta_w, meta_h, software=True)
    else:
        driver = _spawn_headless_driver(watch_bin, meta_w, meta_h, software=bool(software))

    # Build ffmpeg command for crisp YouTube 1080p H.264 + 320 kbps 48 kHz AAC
    ff_cmd: list[str] = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "-framerate",
        str(eff_fps),
        "-i",
        "pipe:0",
    ]
    has_main_wav = wav_p is not None and wav_dur > 0.01
    has_mic_wav = mic_p is not None and mic_dur > 0.01
    if has_main_wav and has_mic_wav:
        ff_cmd.extend(["-i", str(wav_p), "-i", str(mic_p)])
    elif has_main_wav:
        ff_cmd.extend(["-i", str(wav_p)])
    elif has_mic_wav:
        ff_cmd.extend(["-i", str(mic_p)])
    else:
        ff_cmd.extend(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"])

    vf = (
        f"scale={int(target_width)}:{int(target_height)}:flags=lanczos:force_original_aspect_ratio=decrease,"
        f"pad={int(target_width)}:{int(target_height)}:(ow-iw)/2:(oh-ih)/2:color=#0B1020"
    )
    ff_cmd.extend(["-vf", vf])

    if has_main_wav and has_mic_wav:
        fc = (
            f"[1:a]volume={float(music_db):.2f}dB[m];"
            f"[2:a]volume={float(mic_db):.2f}dB[v];"
            "[m][v]amix=inputs=2:duration=longest:normalize=0[aout]"
        )
        ff_cmd.extend(["-filter_complex", fc, "-map", "0:v:0", "-map", "[aout]"])
    else:
        ff_cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])

    ff_cmd.extend([
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "320k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-t",
        f"{duration:.4f}",
        str(out_mp4),
    ])

    ff_proc = subprocess.Popen(
        ff_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    def _drv_send(payload: Mapping[str, Any]) -> dict[str, Any]:
        assert driver is not None and driver.stdin is not None and driver.stdout is not None
        driver.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        driver.stdin.flush()
        raw = driver.stdout.readline()
        if not raw:
            raise RuntimeError("gesso_watch headless driver terminated during export")
        return json.loads(raw)

    try:
        assert ff_proc.stdin is not None
        ev_idx = 0
        n_ev = len(events)
        cursor_xy: tuple[float, float] | None = None
        last_click_t: float | None = None
        last_cursor_sig: tuple[Any, ...] | None = None
        cached_png: bytes | None = None

        for fi in range(total_frames):
            t_cur = fi / float(eff_fps)
            dirty = cached_png is None

            while ev_idx < n_ev and float(events[ev_idx].get("t", 0.0)) <= t_cur + 1e-6:
                ev = events[ev_idx]
                ev_idx += 1
                et = ev.get("type")
                if et == "msgs":
                    msgs = ev.get("msgs") or ()
                    if msgs:
                        _drv_send({"cmd": "apply", "messages": list(msgs)})
                        dirty = True
                elif et == "cursor":
                    cursor_xy = (float(ev.get("x", 0.0)), float(ev.get("y", 0.0)))
                    if ev.get("clicked"):
                        last_click_t = float(ev.get("t", t_cur))

            click_age: float | None = None
            if last_click_t is not None and 0.0 <= (t_cur - last_click_t) <= 0.26:
                click_age = round(t_cur - last_click_t, 3)

            cur_sig = (
                (round(cursor_xy[0], 1), round(cursor_xy[1], 1)) if cursor_xy is not None else None,
                click_age,
            )
            if cur_sig != last_cursor_sig:
                last_cursor_sig = cur_sig
                if cursor_xy is not None:
                    c_msg = _build_cursor_overlay_msg(cursor_xy[0], cursor_xy[1], click_age=click_age)
                    _drv_send({"cmd": "apply", "messages": [c_msg]})
                    dirty = True

            if dirty:
                rep = _drv_send({"cmd": "render_png", "time": t_cur})
                cached_png = base64.b64decode(str(rep.get("png_b64", "")))

            assert cached_png is not None
            ff_proc.stdin.write(cached_png)
            if on_progress is not None and (fi % 5 == 0 or fi == total_frames - 1):
                on_progress((fi + 1) / float(total_frames))

        ff_proc.stdin.close()
        ff_err = ff_proc.stderr.read().decode("utf-8", errors="replace") if ff_proc.stderr else ""
        rc = ff_proc.wait(timeout=120.0)
        if rc != 0:
            raise RuntimeError(f"ffmpeg exited with code {rc}: {ff_err[:400]}")
        return out_mp4
    finally:
        if driver is not None:
            try:
                if driver.stdin is not None:
                    driver.stdin.write('{"cmd":"close"}\n')
                    driver.stdin.flush()
                    driver.stdin.close()
            except Exception:
                pass
            try:
                driver.wait(timeout=2.0)
            except Exception:
                driver.kill()
        if ff_proc.poll() is None:
            try:
                ff_proc.kill()
            except Exception:
                pass


@dataclass(frozen=True)
class RecordingResult:
    """Artifacts produced by one completed Super Studio video/audio recording."""

    mp4_path: Path
    wav_path: Path
    events_path: Path
    duration_sec: float


class StudioSessionRecorder:
    """Zero-lag live session recorder for `GessoStudioApp` (`SPEC-038` / `WRK-044`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: bool = False
        self._exporting: bool = False
        self._export_progress: float = 0.0
        self._last_mp4: Path | None = None
        self._last_error: str | None = None
        self._t0: float = 0.0
        self._fps: int = 30
        self._target_size: tuple[int, int] = (1920, 1080)
        self._viewport: tuple[int, int] = (1280, 780)
        self._events_path: Path | None = None
        self._wav_path: Path | None = None
        self._mp4_path: Path | None = None
        self._audio_engine: Any = None
        self._q: queue.Queue[dict[str, Any] | None] | None = None
        self._writer_thread: threading.Thread | None = None
        self._export_thread: threading.Thread | None = None
        self._last_cursor_log_t: float = -1.0

    @property
    def is_recording(self) -> bool:
        return self._active

    @property
    def is_exporting(self) -> bool:
        return self._exporting

    @property
    def export_progress(self) -> float:
        return self._export_progress

    @property
    def elapsed_sec(self) -> float:
        if not self._active:
            return 0.0
        return max(0.0, time.monotonic() - self._t0)

    @property
    def last_mp4_path(self) -> Path | None:
        return self._last_mp4

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def start(
        self,
        output_dir: str | Path,
        *,
        audio_engine: Any = None,
        initial_msgs: Sequence[Mapping[str, Any]] | None = None,
        viewport: tuple[int, int] = (1280, 780),
        fps: int = 30,
        target_width: int = 1920,
        target_height: int = 1080,
        stem: str = "",
    ) -> Path:
        """Start zero-lag video event + bit-exact C audio recording."""
        with self._lock:
            if self._active:
                raise RuntimeError("Recording is already active")
            if self._exporting:
                raise RuntimeError("Previous recording is still exporting MP4")
            out_dir = Path(output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            tag = stem.strip() or f"super_studio_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            ev_p = out_dir / f"{tag}.events.jsonl"
            wav_p = out_dir / f"{tag}.wav"
            mp4_p = out_dir / f"{tag}.mp4"

            self._events_path = ev_p
            self._wav_path = wav_p
            self._mp4_path = mp4_p
            self._audio_engine = audio_engine
            self._fps = max(15, min(60, int(fps)))
            self._target_size = (int(target_width), int(target_height))
            self._viewport = (max(320, int(viewport[0])), max(240, int(viewport[1])))
            self._last_error = None
            self._export_progress = 0.0
            self._last_cursor_log_t = -1.0

            q: queue.Queue[dict[str, Any] | None] = queue.Queue()
            self._q = q
            self._t0 = time.monotonic()
            self._active = True

            q.put({
                "type": "meta",
                "fps": self._fps,
                "width": self._viewport[0],
                "height": self._viewport[1],
                "target_width": self._target_size[0],
                "target_height": self._target_size[1],
            })
            if initial_msgs:
                q.put({
                    "type": "msgs",
                    "t": 0.0,
                    "vp": [self._viewport[0], self._viewport[1]],
                    "msgs": list(initial_msgs),
                })

            self._writer_thread = threading.Thread(
                target=self._writer_loop,
                args=(ev_p, q),
                name="super-studio-rec-writer",
                daemon=True,
            )
            self._writer_thread.start()

            if audio_engine is not None and hasattr(audio_engine, "start_recording"):
                audio_engine.start_recording(wav_p)

            return mp4_p

    @staticmethod
    def _writer_loop(ev_p: Path, q: "queue.Queue[dict[str, Any] | None]") -> None:
        with ev_p.open("w", encoding="utf-8") as fh:
            while True:
                item = q.get()
                if item is None:
                    break
                fh.write(json.dumps(item, separators=(",", ":")) + "\n")
                fh.flush()

    def record_messages(
        self,
        msgs: Sequence[Mapping[str, Any]],
        *,
        viewport: tuple[int, int] | None = None,
    ) -> None:
        if not self._active or self._q is None or not msgs:
            return
        filtered = [m for m in msgs if m.get("type") != "error"]
        if not filtered:
            return
        t_rel = round(max(0.0, time.monotonic() - self._t0), 4)
        vp = viewport or self._viewport
        self._viewport = (max(320, int(vp[0])), max(240, int(vp[1])))
        self._q.put({
            "type": "msgs",
            "t": t_rel,
            "vp": [self._viewport[0], self._viewport[1]],
            "msgs": filtered,
        })

    def record_cursor(self, x: float, y: float, *, clicked: bool = False) -> None:
        if not self._active or self._q is None:
            return
        now = time.monotonic()
        if not clicked and (now - self._last_cursor_log_t) < 0.032:
            return
        self._last_cursor_log_t = now
        self._q.put({
            "type": "cursor",
            "t": round(max(0.0, now - self._t0), 4),
            "x": round(float(x), 1),
            "y": round(float(y), 1),
            "clicked": bool(clicked),
        })

    def stop(
        self,
        *,
        wait_export: bool = False,
        software: bool | None = None,
        on_progress: Callable[[float], None] | None = None,
        on_done: Callable[[Path | None, str | None], None] | None = None,
    ) -> RecordingResult | None:
        """Stop capture and export the final `1920x1080` YouTube MP4 (async by default)."""
        with self._lock:
            if not self._active:
                return None
            self._active = False
            wall_dur = max(0.0, time.monotonic() - self._t0)
            q = self._q
            w_thr = self._writer_thread
            audio_eng = self._audio_engine
            ev_p = self._events_path
            wav_p = self._wav_path
            mp4_p = self._mp4_path
            fps = self._fps
            tw, th = self._target_size
            self._q = None
            self._writer_thread = None
            self._exporting = True
            self._export_progress = 0.0

        audio_dur = 0.0
        if audio_eng is not None and hasattr(audio_eng, "stop_recording"):
            try:
                _, audio_dur = audio_eng.stop_recording()
            except Exception:
                audio_dur = 0.0

        total_dur = max(0.25, wall_dur, audio_dur)
        if q is not None:
            q.put({"type": "end", "duration": round(total_dur, 4)})
            q.put(None)
        if w_thr is not None:
            w_thr.join(timeout=3.0)

        assert ev_p is not None and wav_p is not None and mp4_p is not None

        def _do_export() -> RecordingResult:
            try:
                def _prog(frac: float) -> None:
                    self._export_progress = max(0.0, min(1.0, float(frac)))
                    if on_progress is not None:
                        on_progress(self._export_progress)

                out = export_recording_to_mp4(
                    ev_p,
                    wav_p,
                    mp4_p,
                    fps=fps,
                    target_width=tw,
                    target_height=th,
                    software=software,
                    on_progress=_prog,
                )
                self._last_mp4 = out
                self._last_error = None
                self._export_progress = 1.0
                if on_done is not None:
                    on_done(out, None)
                return RecordingResult(mp4_path=out, wav_path=wav_p, events_path=ev_p, duration_sec=total_dur)
            except Exception as exc:
                self._last_error = str(exc)
                if on_done is not None:
                    on_done(None, str(exc))
                raise
            finally:
                self._exporting = False

        if wait_export:
            return _do_export()

        def _bg() -> None:
            try:
                _do_export()
            except Exception:
                pass

        self._export_thread = threading.Thread(
            target=_bg,
            name="super-studio-rec-export",
            daemon=True,
        )
        self._export_thread.start()
        return RecordingResult(mp4_path=mp4_p, wav_path=wav_p, events_path=ev_p, duration_sec=total_dur)

    def close(self) -> None:
        """Stop any in-flight recording cleanly during app shutdown (without blocking on MP4)."""
        with self._lock:
            was_active = self._active
            self._active = False
            q = self._q
            w_thr = self._writer_thread
            audio_eng = self._audio_engine
            self._q = None
            self._writer_thread = None
        if was_active:
            if audio_eng is not None and hasattr(audio_eng, "stop_recording"):
                try:
                    audio_eng.stop_recording()
                except Exception:
                    pass
            if q is not None:
                q.put(None)
            if w_thr is not None:
                w_thr.join(timeout=2.0)
