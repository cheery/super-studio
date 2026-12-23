# SPEC-038 — Built-in YouTube 1080p Video & Bit-Exact 48 kHz Audio Recorder

- **Work Card:** `WRK-044`
- **Status:** Verified (shipped)
- **Seams:** `engine/native/studio_audio_slots.c`, `engine/live_audio.py`, `engine/recorder.py`, `ui/commands.py`, `ui/gesso_app.py`, `tools/record_youtube_demo.py`

## 1. Goals

Let a composer record a YouTube-ready **`1920×1080` 30 fps H.264 + 320 kbps 48 kHz stereo AAC `.mp4`** video directly from inside Super Studio with one click (`● Rec` in the Topbar or `F9`):
1. **Bit-Exact 48 kHz Audio Capture (`studio_audio_slots.c` + `live_audio.py`)**:
   - Lock-free single-producer/single-consumer (SPSC) stereo float32 ring buffer (`262,144` frames ≈ 5.46 s cushion) fed directly by `studio_render_block_f32` / `studio_render_block_mix_f32`.
   - Zero mutex, zero allocations on the C audio thread, zero audible glitching, exact sample-clock continuity during both active playback, Piano Roll audition clicks, WASM/Track/Score playback, and silent thinking pauses.
2. **Zero-Lag Event-Stream Video Recording + Fast `1920×1080` MP4 Export (`engine/recorder.py`)**:
   - While recording, tees outbound Gesso NDJSON updates (`scene_update`, `overlay_patch`, `toast`) + mouse pointer positions & clicks with monotonic timestamps into `<project>/recordings/<stem>.events.jsonl` (`< 0.2 ms` per event, zero FPS drop while composing).
   - On Stop, exports `<project>/recordings/<stem>.mp4` on a background thread via `gesso_watch --headless-driver` (Vulkan GPU ~68 fps with automatic software fallback) + smart unchanged-frame PNG caching + vector cursor arrow & click ripple overlay (`z_layer=99`) piped straight into `ffmpeg` scaled/padded cleanly to exact YouTube **`1920×1080`** (`#0B1020` studio background) and muxed with `<stem>.wav`.
3. **Standalone Re-Export / Voiceover Remix CLI (`tools/record_youtube_demo.py`)**:
   - Re-exports any saved `<stem>.events.jsonl` + `<stem>.wav` at `1080p` (`1920x1080`) or `4K` (`3840x2160`) and optionally mixes in an external microphone voiceover WAV (`--mic voiceover.wav --music-db -3`).

## 2. Worked Examples (POS & NEG)

### POS-01 — Deterministic C Audio Ring-Buffer Capture
- Arm `audio.start_recording(wav_path)`, trigger `audition_note(69, velocity=0.9, duration_sec=0.25)`, render `48000` frames via `audio.fill(4096)` (1.0 s), call `audio.stop_recording()`.
- Output WAV is `48000 Hz`, 2 channels, `~1.0 s` duration, with non-zero finite RMS (`> 0.01`, peak `<= 1.0`).

### POS-02 — End-to-End 1080p YouTube MP4 Export
- Start `StudioSessionRecorder` on a `GessoStudioApp`, log 3 UI updates + cursor movement + click + 1.0 s captured audio, stop & export.
- `ffprobe` confirms: `width=1920`, `height=1080`, `codec_name=h264`, `pix_fmt=yuv420p`, `r_frame_rate=30/1`, audio `codec_name=aac`, `sample_rate=48000`, `channels=2`, `duration >= 0.8 s`.

### NEG-01 — Stop When Not Recording / Missing `ffmpeg` Handling
- Calling `studio.rec_stop` when idle returns a clean error/notice without crashing.
- If recording is active when `studio.close()` is called, the audio drainer thread stops cleanly without hanging or leaking file descriptors.
