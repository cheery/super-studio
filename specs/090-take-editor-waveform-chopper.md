# SPEC-090: Take Editor Interactive Waveform Trimmer & Chopper (`WRK-098`)

## 1. Goal & Scope

Give musicians a tactile, zero-data-loss waveform trimming, slicing, splitting, and normalization studio directly inside the **Take Inspector** (`realization` Kind Editor), especially for live microphone recordings (`Mic Take`), imported audio samples, and rendered takes.

## 2. Architecture & Shared Seams

### A. Audio Buffer & Blob Helpers (`engine/audio_io.py`)
Pure `numpy` + stdlib helpers (outside `core/`, keeping `G06-core-boundary` clean):
1. `apply_raised_cosine_fades(audio: np.ndarray, sample_rate: int, *, fade_in_ms: float = 5.0, fade_out_ms: float = 5.0) -> np.ndarray`:
   - Applies smooth `0.5 * (1 - cos(pi * t))` (`C¹`-continuous, `T03`) fade-in and fade-out clamped to at most half the buffer length so short slices never clip or distort.
2. `trim_audio_buffer(audio: np.ndarray, sample_rate: int, *, start_sec: float, end_sec: float, fade_ms: float = 5.0) -> np.ndarray`:
   - Extracts `[start_sec, end_sec)` with `end_sec - start_sec >= 0.02` s (`MIN_SLICE_SEC`), applying smooth edge fades (`fade_ms >= 0.0`). Fails closed (`ValueError`) on invalid or empty ranges.
3. `detect_silence_bounds(audio: np.ndarray, sample_rate: int, *, threshold_db: float = -42.0, pad_ms: float = 15.0, min_dur_sec: float = 0.02) -> tuple[float, float]`:
   - Scans frame peak envelope to return `(start_sec, end_sec)` tightly wrapping non-silent audio plus `pad_ms` margin clamped to `[0.0, total_sec]`. Returns `(0.0, total_sec)` if the entire file is silent or below `min_dur_sec`.
4. `normalize_audio_buffer(audio: np.ndarray, *, target_peak_db: float = -1.0) -> np.ndarray`:
   - Scales stereo float32 audio uniformly so `max(abs(audio))` reaches `10^(target_peak_db / 20)`. Fails closed (`ValueError`) on completely silent buffers (`peak < 1e-6`).

### B. Canonical CommandBus Verbs (`ui/cmd/sampler.py`)
All mutations execute inside **1 atomic Undo step**, write new WAV blobs content-addressed via `c.blob_store.store_pcm(pcm, sr)` (**never deleting or mutating existing `audio/<sha>.wav` blobs**), and preserve provenance:
1. `take.trim <take_id> start=<sec> end=<sec> [fade_ms=5] [as_new=auto|true|false] [name=<str>]`
   - `as_new=auto`: updates mutable takes (`take.is_editable`) in place (1-step Undo restores the exact original `audio_sha256` & `duration_sec`!), and automatically creates a new `realization` node (`<Name> (Slice N)`) when `take` is derived (`not take.is_editable`).
   - `as_new=true`: always creates a new `realization` node (`metadata["cropped_from"] = take.id`, preserving original take untouched).
   - `as_new=false`: rejects derived takes fail-closed (`ValueError`).
2. `take.split <take_id> at=<sec> [fade_ms=5]`
   - Splits `take` at `at` (`0.02 <= at <= dur - 0.02`) into **two new** `realization` nodes (`<Name> Pt 1` & `<Name> Pt 2`) in 1 atomic Undo step (leaving original intact if referenced/derived or replacing cleanly — keeping original intact in DAG & chambering `Pt 2` via `on_node_selected` so sequential chopping never destroys earlier takes!).
3. `take.normalize <take_id> [peak_db=-1.0] [as_new=auto|true|false]`
   - Peak-normalizes take audio to `peak_db` (default `-1.0 dBFS`), in-place on mutable takes or as a new take (`<Name> (Norm)`) on derived takes / `as_new=true`.
4. `take.trim_silence <take_id> [threshold_db=-42] [pad_ms=15] [fade_ms=5] [as_new=auto|true|false]`
   - Detects silence bounds via `detect_silence_bounds()` and applies `take.trim` cleanly.

### C. Interactive GPU Take Editor Waveform Chopper (`ui/gesso/take_editor.py`)
Embedded directly inside `_render_realization_editor()` (`ui/gesso/editors_extra.py`) whenever the Take has a valid audio blob:
- **Waveform Canvas (`take_wave_canvas`):** `capture_drag=True, capture_wheel=True` (`T01`).
  - Zoomable/scrollable stereo-peak waveform (`read_audio_peaks` cached by `(sha, bins)`), time ruler, darkened trim-out regions outside `[sel_start, sel_end]`, emerald `[` start handle, sky `]` end handle, amber vertical split cursor (`✂ X.XXs`), and live playhead line during `▶ Play Sel` / `▶ Play Take`.
  - Dragging `[` or `]` handle adjusts trim range; dragging waveform body swipe-selects a new range; single click sets split cursor `cut_sec`; wheel zooms around mouse cursor; `Shift+Wheel` scrolls when zoomed.
- **Toolbar Controls:**
  - `▶ Play Sel` (`btn_take_play_sel`, auditions ONLY `[sel_start, sel_end]` with micro-fade!), `⟿ Auto-Trim` (`btn_take_auto_trim`, snaps `[sel_start, sel_end]` handles to detected silence bounds for visual preview before cutting!), `✂ Crop` (`btn_take_crop`), `✂ Save Slice` (`btn_take_save_slice`), `✂ Split Here` (`btn_take_split`), `⇪ Norm` (`btn_take_norm`), `Fade` dropdown (`take_fade_sel`: `0ms`, `5ms`, `15ms`, `50ms`), `◎ → Sampler` (`btn_take_to_sampler`), plus `−` / `+` / `Fit` zoom buttons.
  - Zero missing-glyph tofu boxes (`T02`): crisp geometric/Unicode symbols (`▶`, `■`, `✂`, `⟿`, `⇪`, `◎`, `−`, `+`).

## 3. Worked Examples (`POS` / `NEG`)

- **POS-1 (Trim Silence & In-Place Crop + 1-Step Undo):** `Mic Take` (`6.0 s`: `1.5 s` silence + `2.5 s` clap/voice + `2.0 s` silence) -> `detect_silence_bounds` returns `(1.485, 4.015)` -> `take.trim <id> start=1.485 end=4.015 fade_ms=5` updates `<id>` to `2.53 s` with new `audio_sha256` while old WAV stays in `audio/` -> `Undo` restores original `6.0 s` `audio_sha256` verbatim.
- **POS-2 (Extract Multiple Slices Without Touching Original):** `take.trim <id> start=0.5 end=1.2 as_new=true` creates `<Name> (Slice 1)` (`0.70 s`) leaving `<id>` unchanged; calling again creates `<Name> (Slice 2)`.
- **POS-3 (Derived Take Safety):** `take.trim <derived_take> start=0.2 end=1.0` (`as_new=auto`) never mutates the derived node — automatically creates a fresh mutable `realization` slice.
- **POS-4 (Split at Cursor):** `take.split <id> at=2.5` creates `Pt 1` (`2.50 s`) and `Pt 2` (`dur - 2.50 s`) in 1 atomic Undo step.
- **NEG-1 (Too-Short / Inverted Range):** `take.trim <id> start=2.0 end=1.5` or `end - start < 0.02` raises `ValueError` without writing any blob or mutating graph.
- **NEG-2 (Pure Silence Normalize):** `take.normalize <silent_take>` raises `ValueError` fail-closed instead of amplifying noise floor to `0 dBFS` or producing `NaN`.
- **NEG-3 (Split Out of Bounds):** `take.split <id> at=0.005` or `at >= dur - 0.01` raises `ValueError` fail-closed.
