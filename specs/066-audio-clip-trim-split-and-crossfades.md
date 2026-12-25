# SPEC-066 — Non-Destructive Audio Clip Trim, Split & Micro-Crossfades on Track Timeline

> Status: **Active** (`WRK-073`)
> Seam: `core/arrange.py`, `engine/mixer_dsp.py`, `engine/runner_mix.py`, `ui/cmd/variations.py`, `ui/gesso/audio.py`, `ui/gesso/track_mixer.py`, `ui/gesso/variations.py`, `ui/gesso/handlers_editors.py`

## 1. Problem & Goal

Live microphone takes (`WRK-054`), sampler renders (`WRK-058`), and neural renders sit directly on Track lanes, yet musicians cannot trim leading breaths/silence by dragging clip edges, apply non-destructive fade-in/fade-out ramps, or rely on bit-exact parity between live Track playback and offline WAV bounce (previously `audio.py`, `runner_mix.py::_sum_clip_events`, and `runner_mix.py::render_track` used 3 divergent default fade implementations, violating Trap `T03`).

`SPEC-066` delivers:
1. One canonical shared DSP helper `engine/mixer_dsp.py::extract_trimmed_faded_clip_segment()` invoked identically by live playback (`ui/gesso/audio.py`) and both offline bounce paths (`engine/runner_mix.py`), plus full trim/fade cache invalidation in `_live_fx_cache`.
2. Micro-crossfade support on `core/arrange.py::split_track_clip_payload()` + `track.split_clip` (`crossfade=0.010` s default smooth half-cosine fades at the split seam).
3. Fail-closed `track.trim_clip` CommandBus verb (1-step atomic Undo, supports `trim_start`, `trim_end`, `fade_in`, `fade_out`, `beat`, `reset=true`).
4. Track Timeline left/right edge-drag trimming on audio clips, proportional trimmed waveform rendering, visual fade-in/out ramp curves, and compact `◢ In` / `◣ Out` / `↺ Trim` controls on the Track selection bar.

## 2. Canonical Schema & DSP Contract

- **Zero `v1` Golden-Fixture Drift (`core/kinds.py`)**:
  - `track.clips[]` keeps `trim_start_sec` (`"0"` default, `>= 0`) and optional `trim_end_sec` (`> trim_start_sec`), `fade_in_sec` (`>= 0`), `fade_out_sec` (`>= 0`) — omitted when `None`.
- **Single-Source Clip DSP (`engine/mixer_dsp.py::extract_trimmed_faded_clip_segment`)**:
  - Slices `audio[trim_start_f : trim_end_f]` clamped to `[0, len(audio)]`.
  - Applies `gain_db` in `float64`.
  - Default half-cosine fades when field is `None`:
    - `fade_in_s = 0.010` s (10 ms)
    - `fade_out_s = min(0.25, clip_tail_sec * 0.45)` when `clip_tail_sec > 0.05 and trim_end_sec is None`, else `0.020` s when `trim_end_sec is not None`, else `0.015` s.
  - Explicit `fade_in_sec = 0` or `fade_out_sec = 0` is honored verbatim (0-sample fade).
  - If `fade_in_n + fade_out_n > len(seg)`, both are scaled proportionally so fades never overlap discontinuously (Trap `T03`).
- **CommandBus Verbs**:
  - `track.trim_clip <track_id> <clip_id> [trim_start=<sec>] [trim_end=<sec|none>] [fade_in=<sec|none>] [fade_out=<sec|none>] [beat=<f>] [reset=true]`
  - `track.split_clip <track_id> <clip_id> [beat=<auto>] [crossfade=0.01]`

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Non-Destructive Trim + Fade Live vs. Offline Bit-Exact Parity (Trap `T03`)
- Given a 2.0 s audio take placed at `beat=0` with `trim_start=0.40`, `trim_end=1.40`, `fade_in=0.12`, `fade_out=0.18`:
  - The first 120 ms smoothly rises from `0.0` with a half-cosine ramp; the final 180 ms smoothly falls to `0.0`.
  - Live `LiveAudioEngine` playback (`_sync_audio_for_track` + `fill()`) and offline `render_track()` / `mixer.bounce` produce identical stereo waveforms (`max_abs_diff < 1e-4`), and updating `fade_in` invalidates `_live_fx_cache` cleanly.

### `POS-02`: `S` Split on Raw Mic / Audio Clip with Click-Free Micro-Crossfades
- Splitting a continuous 440 Hz sine audio take at `beat=2.0` via `track.split_clip` (or `S` key in Gesso Track Editor) produces two contiguous clips (`left` `trim_end_sec=1.0, fade_out_sec=0.01`, `right` `start_beat=2.0, trim_start_sec=1.0, fade_in_sec=0.01`), preserving exact timing with zero sample-to-sample DC clicks at the cut seam.

### `POS-03`: Track Timeline Left/Right Edge-Drag Trimming & `reset=true`
- Dragging a clip's left edge right by `1.0` beat advances both `start_beat` (+1.0 b) and `trim_start_sec` (+0.5 s @ 120 BPM) so musical timing stays locked while leading breath is trimmed.
- Dragging the right edge left by `1.0` beat sets `trim_end_sec` (`orig_end - 0.5 s`).
- Running `track.trim_clip <tid> <cid> reset=true` restores the untrimmed clip cleanly in 1 Undo step.

### `NEG-01`: Fail-Closed Validation
- `track.trim_clip <tid> <cid> trim_start=-0.5` fails closed (`>= 0`).
- `track.trim_clip <tid> <cid> trim_start=1.2 trim_end=1.0` fails closed (`trim_end_sec must be > trim_start_sec`).
- `track.trim_clip <tid> <cid> trim_end=99.0` (exceeding source clip duration) fails closed.
- `track.trim_clip <tid> <cid> fade_in=-0.1` fails closed.
