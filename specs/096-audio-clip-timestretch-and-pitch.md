# SPEC-096: Non-Destructive Audio Clip Time-Stretch & Pitch-Shift (`take.stretch` & BPM Fit)

- **Status:** Draft (`WRK-106`)
- **Owner:** `engine/audio_io.py`, `engine/runner.py`, `ui/cmd/sampler.py`, `ui/gesso/take_editor.py`
- **Invariants:** Pure NumPy offline-testable DSP (zero external binary dependencies), full Provenance-DAG `Derivation` + topological `node.recompute`, 1-step Undo/Redo, fail-closed validation, `G06` clean (`core/` untouched), live & offline audio parity.

## 1. Problem & Goal

Musicians importing external `.mp3`/`.wav` loops (`BUG-121`) or recording acoustic takes often have material at a different tempo or pitch than the active `#project.bpm` / `#project.key`. Super Studio needs a non-destructive, provenance-tracked time-stretch and pitch-shift operation (`take.stretch`) plus a tactile Take Editor strip (`⧖ Stretch` & `♫ Fit BPM`) that lets musicians:

1. Time-stretch audio independently of pitch (`rate` in `[0.25, 4.0]`, where `rate > 1.0` plays faster/shorter and `rate < 1.0` plays slower/longer).
2. Pitch-shift audio independently of duration (`semitones` in `[-24.0, +24.0]`).
3. Fit any loop to an exact bar count (`fit_bars`, e.g., `1`, `2`, `4`, `8` bars) at `#project.bpm`, optionally linking `#project.bpm` as a live DAG input (`follow_bpm=true`) so changing project tempo marks the stretched take `STALE` and `↻ Recompute` re-stretches it cleanly.
4. Choose the right DSP algorithm for the source material:
   - `pv` (default): Stereo-phase-coherent Identity Phase-Locked Phase Vocoder (`win=2048`, 75% Hann overlap) for melodic, harmonic, vocal, and polyphonic audio.
   - `wsola`: Waveform Similarity Overlap-Add (`win=1024`, 50% Hann COLA, `±256`-sample cross-correlation search) for crisp drums and percussive loops without transient smearing.
   - `tape`: Classic coupled varispeed resampling (vinyl slowdown / creative pitch+speed shift).

## 2. DSP Contract (`engine/audio_io.py`)

```python
stretch_audio_buffer(
    audio: np.ndarray,
    sample_rate: int,
    *,
    rate: float = 1.0,
    semitones: float = 0.0,
    mode: str = "pv",
    fade_ms: float = 5.0,
) -> np.ndarray
```

- **Bounds (fail-closed):**
  - `audio.shape[0] == 0` -> `ValueError`.
  - `rate` outside `[0.25, 4.0]` or non-finite -> `ValueError`.
  - `semitones` outside `[-24.0, 24.0]` or non-finite -> `ValueError`.
  - `mode` not in `("pv", "wsola", "tape")` -> `ValueError`.
- **Duration invariant:**
  - For `mode in ("pv", "wsola")`: output frame count equals `max(1, int(round(len(audio) / rate)))` independent of `semitones`.
  - For `mode == "tape"`: `eff_rate = rate * (2.0 ** (semitones / 12.0))` (clamped to `[0.125, 8.0]`), output frame count equals `max(1, int(round(len(audio) / eff_rate)))`.
- **Stereo & quality invariants:**
  - Output is `float32` shape `(N_out, 2)`, finite, bounded in `[-0.995, 0.995]`, with `C¹` raised-cosine edge fades (`fade_ms`).
  - `pv` preserves L/R inter-channel phase difference (stereo panning/width intact) and pitch accuracy within `±15 cents` on a pure sine test.
  - `wsola` preserves transient peak sharpness on percussive impulses.

## 3. CommandBus & Provenance Contract (`ui/cmd/sampler.py`, `engine/runner.py`)

```
take.stretch <take_id> [rate=1.0] [semitones=0] [mode=pv|wsola|tape]
             [fit_bars=<float>] [src_bpm=<float>] [follow_bpm=auto|true|false]
             [fade_ms=5] [as_new=auto|true|false] [name=<str>]
```

- **Tempo-fit computation:**
  - If `fit_bars` is provided (`> 0`): compute `target_sec = fit_bars * beats_per_bar * (60.0 / project_bpm)` using the active Track's `time_sig` (default `4/4`) and `#project.bpm`, then `rate = dur_s / target_sec`.
  - Else if `src_bpm` is provided (`> 0`): compute `rate = project_bpm / src_bpm`.
  - When `fit_bars` or `src_bpm` is used and `follow_bpm` is `"auto"` or `true`, attach `#project.bpm` (`inputs={"take": take.id, "bpm": bpm_node.id}`) so subsequent `bpm <new>` edits automatically mark the derived take `STALE` and `node.recompute` re-stretches it to the new tempo!
- **Immutability & DAG (`WRK-104` parity):**
  - Default `as_new=auto` creates a live `Derivation(command="take.stretch", ...)` child on derived takes (and when `follow_bpm` attaches `#project.bpm`), and refuses `as_new=false` on immutable derived takes until thawed.
  - Original content-addressed `audio/<sha>.wav` blobs are never overwritten.
  - `engine/runner.py::_recompute_take_transform_stale()` supports `"take.stretch"` (re-evaluating `fit_bars` / `src_bpm` against current `inputs["bpm"]` when linked, or fixed `rate`/`semitones`/`mode`).

## 4. Take Editor UI Contract (`ui/gesso/take_editor.py`)

- Adds a compact **`⧖ Stretch / Pitch`** strip inside the Take Sample Chopper card (`btn_take_rate_dec`, `btn_take_rate_inc`, `btn_take_pitch_dec`, `btn_take_pitch_inc`, `take_stretch_mode_sel`, `take_fit_bars_sel`, `btn_take_stretch`).
- Labels use `ƒ Stretch` on derived takes to signal non-destructive DAG child derivation (`WRK-104`), and crisp geometric ASCII/Unicode symbols (`⧖` avoided if tofu — verify DejaVuSans glyph support and use `⇄`/`~`/`±`/`ƒ` cleanly per Trap `T02`!).
- Note on Trap `T02`: DejaVuSans lacks `⧖` (U+29D6) — use `↔` (U+2194, verified in DejaVuSans!) for Time-Stretch (`↔ Stretch` / `ƒ Stretch`) and `♪` for Pitch!

## 5. Worked Examples

### POS-01: Independent Time-Stretch & Pitch-Shift (`pv` & `wsola`)
- Input: 2.0 s `440 Hz` stereo sine @ 48 kHz (`96,000` frames).
- `stretch_audio_buffer(pcm, 48000, rate=0.5, semitones=0.0, mode="pv")` -> `192,000` frames (`4.0 s`), dominant frequency `440 Hz ± 10 Hz`.
- `stretch_audio_buffer(pcm, 48000, rate=1.0, semitones=7.0, mode="pv")` -> `96,000` frames (`2.0 s`), dominant frequency `659.25 Hz ± 15 Hz` (perfect fifth up, duration unchanged).
- `stretch_audio_buffer(drums, 48000, rate=1.25, semitones=0.0, mode="wsola")` -> `round(len(drums) / 1.25)` frames, crisp transient crest factor preserved.

### POS-02: Provenance DAG `take.stretch` with Live BPM Fit & Topological Recompute
- Project at `120 BPM` (`4/4`): 2.5 s editable source loop `take_src`.
- Run `take.stretch take_src fit_bars=1 mode=wsola` -> `target_sec = 2.0 s` (`rate = 1.25`), creates live derived take `take_fit` (`duration = 2.0 s`) with `origin.command == "take.stretch"` and `inputs = {"take": (take_src.id,), "bpm": (bpm_node.id,)}`.
- Change project tempo: `bpm 150` -> `take_fit` becomes `STALE`!
- Run `node.recompute take_fit` -> recomputes cleanly to `1.60 s` (`4 beats @ 150 BPM`), `FRESH`!
- Undo reverts cleanly in 1 step.

### NEG-01: Fail-Closed Validation & Derived Immutability Guard
- `take.stretch take_src rate=0.1` -> fails closed (`rate` outside `[0.25, 4.0]`).
- `take.stretch take_src semitones=36` -> fails closed (`semitones` outside `[-24, +24]`).
- `take.stretch take_src mode=magic` -> fails closed (unsupported mode).
- `take.stretch take_fit rate=1.1 as_new=false` on an immutable derived take -> fails closed (must thaw first or derive a child).
