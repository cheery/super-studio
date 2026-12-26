# SPEC-080 · Peripheral-Vision End-of-Track / Loop Countdown & Optional Final-Bar Audio Cue (`WRK-082`)

## Problem

When playing live on a MIDI keyboard over a backing Track or Phrase (e.g., jamming violin over `noir_bossa_demo`), the musician's gaze stays on the keyboard rather than the small scrolling playhead. When playback reaches the end of the Track or wraps around a long Loop region, the backing music cuts off or jumps back unexpectedly with no advance warning.

## Design Contract

### 1. Pure-Stdlib Countdown Logic (`core/transport_cue.py`, `G06` clean)
- **`VALID_END_CUE_MODES = ("visual", "audio", "off")`** (default `"visual"`).
- **`EndCueState`** (frozen dataclass):
  - `active: bool`
  - `is_loop: bool` (`True` when warning before a loop wrap, `False` when warning before track/song end)
  - `is_final_bar: bool` (`True` during the last `1 * bpb` beats)
  - `bars_left: int` (`2` during penultimate bar, `1` during final bar)
  - `beat_in_bar: int` (1-indexed beat inside the current warning bar, `1..total_beats_in_bar`)
  - `total_beats_in_bar: int` (`max(1, int(math.ceil(bpb)))`)
  - `beats_left_in_bar: int` (countdown inside the bar, e.g. `4, 3, 2, 1`)
  - `remaining_beats: float` (exact beats until `end_beat`)
  - `remaining_sec: float`
  - `progress_frac: float` (`0.0` at start of warning window -> `1.0` at `end_beat`)
  - `headline: str` (`"END IN 2 BARS"`, `"FINAL BAR"`, `"LOOP IN 2 BARS"`, `"LOOP FINAL"`)
- **`compute_end_cue_state(cur_beat, end_beat, *, bpb=4.0, bpm=120.0, start_beat=0.0, warn_bars=2, min_span_bars=4, is_loop=False) -> EndCueState`**:
  - Returns `active=False` if `end_beat <= start_beat`, `cur_beat < start_beat`, `cur_beat >= end_beat`, `span_beats < min_span_bars * bpb - 1e-4`, or `remaining_beats > warn_bars * bpb`.
  - When `0 < remaining_beats <= warn_bars * bpb`:
    - `bars_left = 1` if `remaining_beats <= bpb + 1e-4` else `min(warn_bars, int(math.ceil(remaining_beats / bpb)))`
    - `pos_in_warn_bar = (bpb - (remaining_beats % bpb)) % bpb` (handled cleanly at exact bar boundaries so beat 1 starts at `0.0` elapsed!)
    - `beat_in_bar = max(1, min(total_beats_in_bar, int(math.floor(elapsed_in_bar + 1e-6)) + 1))`

### 2. Peripheral-Vision 30 Hz Overlay & Optional Final-Bar Audio Cue (`ui/gesso/zen_transport.py`)
- Computed inside `_build_transport_overlay()` on every 30 Hz tick (zero full-scene rebuilds!).
- Active during `self.is_playing` when `self._end_cue_mode != "off"` and not currently showing MIDI `● COUNT-IN`:
  - `play_mode == "track"`:
    - If `self._tr_loop_enabled` and `self._tr_loop_range` is set: `(start_b, end_b) = self._tr_loop_range`, `is_loop = True`.
    - Otherwise: `start_b = 0.0`, `end_b = _tr_total_beats(tr)` (or exact audio duration in beats when no active track), `is_loop = False`.
  - `play_mode in ("melody", "realization")` on a `phrase` with `length_bars >= 4`: `start_b = 0.0`, `end_b = length_bars * bpb`, `is_loop = True`.
  - `play_mode == "score"` on a `score` with `>= 4` bars: `start_b = 0.0`, `end_b = _score_total_beats(score)`, `is_loop = True`.
- **Visual design (zero tofu, high peripheral contrast):**
  - Full-width viewport top-edge glow strip (`y = 44.0`, width `vw`, `5 px` amber `#F59E0B` at 2 bars left, `7 px` bright pulsing rose-crimson `#F43F5E` on the final bar).
  - Centered translucent dark pill (`y = 54.0`, `w = 336 px`, `h = 40 px`, crisp border) showing `headline` (`▶ END IN 2 BARS` / `● FINAL BAR` / `↻ LOOP IN 2 BARS` / `↻ LOOP FINAL`), meter-accurate beat boxes `[1]..[N]`, and a bottom depletion bar.
- **Audible cue (`end_cue_mode == "audio"`):**
  - Fires a soft wooden cue ping via `self.audio.audition_note(...)` once per beat during `state.is_final_bar` (accented slightly on beat `1` and final beat `N`), deduplicated by `(bars_left, beat_in_bar)` and reset cleanly on stop/seek/wrap.

### 3. CommandBus, Persistence & UI Controls
- Persisted in `~/.config/super-studio/ui_prefs.json` under `"end_cue_mode"` (`"visual"` default; isolated under `PYTEST_CURRENT_TEST`).
- CommandBus verb: `view.end_cue [visual|audio|off|toggle]` (fail-closed on unknown mode).
- Compact `End Cue` selector (`Visual` / `+Click` / `Off`) inside `▦ MIDI` modal (`ui/gesso/midi_mic.py`) with zero Track toolbar bloat.

## Worked Examples

### POS-1: 32-Bar `noir_bossa_demo` (4/4 @ 102 BPM) Entering Bar 31 & Bar 32
- `end_beat = 128.0`, `bpb = 4.0`, `is_loop = False`:
  - At `cur_beat = 119.5` (Bar 30.88): `remaining_beats = 8.5 > 8.0` -> `active=False` (silent, zero clutter).
  - At `cur_beat = 120.1` (Bar 31.02): `remaining_beats = 7.9` -> `active=True`, `bars_left=2`, `is_final_bar=False`, `beat_in_bar=1`, `headline="END IN 2 BARS"` (amber strip + pill).
  - At `cur_beat = 124.2` (Bar 32.05): `remaining_beats = 3.8` -> `active=True`, `bars_left=1`, `is_final_bar=True`, `beat_in_bar=1`, `headline="FINAL BAR"` (rose-crimson strip + pill + optional click 1/4).
  - At `cur_beat = 127.1` (Bar 32.78): `remaining_beats = 0.9` -> `active=True`, `bars_left=1`, `is_final_bar=True`, `beat_in_bar=4`, `beats_left_in_bar=1` (click 4/4).

### POS-2: 3/4 Waltz (`bpb = 3.0`) & Long 8-Bar Loop Region (`B9–B16`, `beats 32..64`)
- `3/4` with 8 bars (`end_beat = 24.0`): `warn_bars=2` activates at `cur_beat = 18.0` with `total_beats_in_bar = 3` (`[1][2][3]`).
- Loop `B9–B16` (`start_beat=32.0, end_beat=64.0, is_loop=True`): activates at `cur_beat = 56.0` with `headline="LOOP IN 2 BARS"`, switches to `"LOOP FINAL"` at `60.0`.

### NEG-1: Short 2-Bar Drum Loop (`span = 8.0 beats < 4 bars`)
- `compute_end_cue_state(cur_beat=5.0, end_beat=8.0, bpb=4.0, min_span_bars=4)` -> `active=False` (never flashes constantly on tight beat loops).

### NEG-2: Invalid `view.end_cue` Mode
- `view.end_cue banana` -> fail-closed `CommandResult(ok=False)` leaving `self._end_cue_mode` unchanged.
