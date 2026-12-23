# SPEC-050: Live Audio / Microphone Recording (`WRK-054`)

- **Status:** Verified (shipped 2026-12-23)
- **Card:** `WRK-054`
- **Shared seam:** `engine/mic_capture.py` ↔ `ui/cmd/live_io.py` ↔ `ui/gesso/midi_mic.py` ↔ `ui/gesso/track_mixer.py`

## Problem

Recording real Finnish vocals, humming melody sketches, or tracking an acoustic guitar/percussion take directly into Super Studio currently requires recording in an external DAW (Reaper) and manually importing files. Musicians need a zero-new-dependency live microphone capture workflow inside Super Studio that plays backing tracks cleanly in headphones, shows live input metering, trims round-trip latency, and commits recordings directly as portable content-addressed canonical `realization` nodes wired onto the active Track (and Mixer FX chain) with full Undo/Redo.

## Contract

### 1. Audio Input Discovery & Capture Engine (`engine/mic_capture.py`)
- `AudioInputDevice(device_id, name, backend)` with `list_audio_inputs()` always offering `"default"` (`Default Mic (PipeWire/ALSA)`) plus discovered ALSA hardware capture devices from `arecord -l`.
- `MicMeterSnapshot(peak, rms, peak_dbfs, clipping, elapsed_sec, monitoring, recording)`.
- Streaming PCM capture backends (zero new pip packages):
  - `PipeWireAlsaInputBackend`: launches `pw-record --format=f32 --rate=48000 --channels=1 -` (primary on PipeWire desktops, zero audio device contention with live playback) with `arecord -q -f FLOAT_LE -r 48000 -c 1 -t raw` fallback.
  - `MockAudioInputBackend`: deterministic injectable float32 PCM chunk stream for offline testing.
- `LiveMicRecorder`:
  - `start_monitor(device_id)` / `stop_monitor()`: lightweight daemon thread reading 512-frame blocks and updating live peak/RMS/clipping meters without recording to memory.
  - `start_recording(device_id, sample_rate=48000, latency_ms=45.0)` / `stop_recording()`: captures float32 PCM blocks into memory, applies exact round-trip latency trim (`round(latency_ms * sr / 1000)` leading frames, safely clamped when audio is shorter), applies click-free 8 ms fade-in / 12 ms fade-out, converts mono → stereo float32 (`ensure_stereo_f32`), writes content-addressed `<project_dir>/audio/<sha256>.wav`, and returns `(sha256, wav_path, duration_sec, metrics)`.

### 2. CommandBus Verbs (`ui/cmd/live_io.py`)
- `mic.devices` — list available audio input devices.
- `mic.monitor <on|off> [device=default]` — enable/disable live input level metering.
- `mic.rec_start [track=<id>] [lane=<lane_id>] [beat=<float>] [device=default] [latency_ms=45] [backing=true|false] [name="Mic Take"]` — arm & start live microphone recording (optionally triggering backing Track playback).
- `mic.rec_stop` — stop capture, commit content-addressed WAV into `<project_dir>/audio/<sha256>.wav`, create canonical source `realization` node (`metrics.engine_id == "mic_record"`), and place a clip on the armed editable Track lane at `start_beat` (auto-expanding `length_bars` if needed).

### 3. Unobtrusive Track Timeline UI (`ui/gesso/midi_mic.py` + `ui/gesso/track_mixer.py`)
- Compact `◉ Mic` button in the Track Timeline header (`● Mic` crimson while recording; zero Topbar bloat, zero emoji tofu boxes).
- Clicking `◉ Mic` opens a floating Live Microphone Recorder modal (`z_layer=10` / `layer=10`) with Device selector + `↻ Scan`, Target Lane selector, Round-Trip Latency offset (`0..120 ms`), Backing Track toggle, live 30 Hz Input Level VU meter bar (`-60..0 dBFS` + clip indicator), `Monitor` toggle, and `● Record Take` / `■ Stop & Place`.

## Worked Examples

### POS-01: Latency-Trimmed Mic Take Committed as Portable Canonical `realization` + Track Clip
- **Input:** Feed `1.0 s` mock PCM (`48,000` samples) containing an impulse at sample `4,800` (`100 ms`), with `latency_ms=50.0` (`2,400` samples), via `mic.rec_start track=<tr_id> beat=4.0 latency_ms=50` → `mic.rec_stop`.
- **Expected:**
  - `<project_dir>/audio/<sha256>.wav` exists, exact length `48,000 - 2,400 = 45,600` frames (`0.95 s`), impulse shifted cleanly to sample `2,400` (`50 ms` earlier!).
  - Canonical `realization` node created with `audio_sha256`, `duration_sec == 0.95`, `metrics.engine_id == "mic_record"`.
  - Clip automatically placed on active Track lane at `start_beat == 4.0`, and `project.check` reports `0` missing blobs.

### POS-02: Live Input Level Metering & Clipping Indicator
- **Input:** Enable `mic.monitor on` with a mock `-6 dBFS` sine chunk followed by a `0.995` clipping chunk.
- **Expected:** `meter_snapshot()` reports `peak ≈ 0.50` (`-6 dBFS`, `clipping=False`) then `peak >= 0.99` (`clipping=True`).

### POS-03: Undo / Redo & Mixer Bounce Compatibility
- **Input:** Stop recording to place clip on Track, then run `history.undo` and `history.redo`.
- **Expected:** Clip placement cleanly undoes/redoes; recorded WAV loads identically in `LiveAudioEngine` and offline `mixer.bounce`.

### NEG-01: Empty Capture Guard & Derived Track Safety
- **Input:** `mic.rec_start` followed immediately by `mic.rec_stop` with `0` captured frames, or recording while a derived immutable Track is focused.
- **Expected:** Empty recording returns a clean no-op without writing a 0-byte WAV or corrupting the graph; derived Track creates the canonical `realization` node safely in the DAG without mutating the immutable Track (notifying the user).
