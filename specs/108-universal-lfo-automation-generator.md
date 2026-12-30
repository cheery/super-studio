# SPEC-108: Universal Tempo-Synced `∿ LFO` Automation Generator (`WRK-125`)

> **Status:** Active (`WRK-125`)
> **Goal:** Let musicians drive **any** automatable parameter in Super Studio (`gain_db`, `pan`, `send.*`, `bpm`, WASM FX `<idx>:knob.*`, Voice WASM synth `knob.*`, Phrase `vocal.*`) with tempo-synced or Hz-based LFO curves (`Pulse`, `Tri`, `Sine`, `Saw ↑`, `Saw ↓`) directly from the Gesso UI and CommandBus, with automatic anti-click trapezoid edge smoothing, optional fade envelopes, 1-step Undo, and zero canonical `v1` schema changes.

---

## 1. Architectural Invariants

1. **Zero Schema Change (`v1` compatible):** LFOs compile directly into standard canonical `curve` node breakpoint arrays (`[{"beat": ..., "value": ..., "interp": "linear"|"step"}]`). Therefore every LFO automatically runs identically in both the C live audio engine (`engine/live_audio.py`) and offline bounces (`engine/mixer_dsp.py::evaluate_automation_samples()`), with zero extra DSP paths.
2. **Pure-Stdlib Core (`G06-core-boundary`):** All LFO waveform synthesis, tempo-sync rate parsing, anti-click trapezoid edge math, envelope shaping, and parameter range defaults live in pure-stdlib `core/lfo.py`.
3. **Anti-Click by Default (`Trap T03`):** Hard `step` jumps on `gain_db` or filter knobs cause audible transient clicks/pops (observed on *Kromin korina* at `+9 dB`). `pulse`, `saw_up`, and `saw_down` default to `smooth_ms=4.0` (creating smooth trapezoid `linear` edge ramps of `~4 ms`, clamped safely to `<= 18%` of half-period), while `smooth_ms=0` emits exact `step` jumps when deliberately requested.
4. **Point-Budget Safety:** `max_points` (default `4096`) automatically coarsens high-density sine approximations or long spans so `studio.json` stays compact and live curve rendering stays `< 1 ms`.

---

## 2. Pure Core API (`core/lfo.py`)

- `LFO_SHAPES = ("pulse", "tri", "sine", "saw_up", "saw_down")`
- `LFO_RATES = (("1/1", 4.0), ("1/2", 2.0), ("1/4", 1.0), ("1/8", 0.5), ("1/16", 0.25), ("1/32", 0.125))`
- `LFO_ENVELOPES = ("flat", "fade_in", "fade_out", "swell")`
- `parse_lfo_rate_beats(*, rate: str | None = None, hz: float | None = None, bpm: float = 120.0) -> float`
  - Converts `"1/32"` -> `0.125` beats, or free `hz=12.0` at `bpm=89.0` -> `(89/60)/12 = 0.123611` beats/cycle.
  - Fails closed (`ValueError`) on unknown `rate`, non-positive `hz`, or `hz > 40.0` (above LFO band).
- `default_lfo_range_for_param(target_param: str, unit: str = "", *, base_bpm: float = 120.0) -> tuple[float, float]`
  - `gain_db` / `dB`: `(-18.0, 0.0)`
  - `pan`: `(-0.8, 0.8)`
  - `bpm`: `(max(20.0, base_bpm - 12.0), min(320.0, base_bpm + 12.0))`
  - `send.*` / `send`: `(0.0, 0.85)`
  - `knob.*` / `:knob.*` / `vocal.*` / `norm`: `(0.15, 0.90)`
- `generate_lfo_points(duration_beats: float, *, shape: str = "pulse", period_beats: float = 0.5, low: float = -18.0, high: float = 0.0, duty: float = 0.5, smooth_ms: float = 4.0, bpm: float = 120.0, phase: float = 0.0, envelope: str = "flat", max_points: int = 4096) -> list[dict[str, Any]]`
  - Returns strictly monotonic `beat` points in `[0.0, duration_beats]` with `value` inside `[min(low, high), max(low, high)]` and `interp` in `("linear", "step")`.
  - Envelope behavior:
    - `"flat"`: full `low..high` swing across `[0, dur]`.
    - `"fade_in"`: amplitude grows linearly from `0` at `t=0` to full at `t=dur` around the anchor (`high` for `gain_db`-like downward chops or midpoint `0.5*(lo+hi)` for symmetric waves — specifically scales `(val - anchor)` by `env(t)` where `anchor = high` if `high <= 0 and low < high` else `0.5*(low+high)`!).
    - `"fade_out"`: full at `t=0`, decays cleanly toward `low` (for `gain_db` shutdown) or `anchor` at `t=dur` (when `low < -6` and `high > low`, fades both `hi` and `lo` smoothly down toward `low`, matching *Kromin korina*'s machine-shutdown fade!).
    - `"swell"`: `0 -> 1 -> 0` triangular bell envelope across `[0, dur]`.

---

## 3. CommandBus Surface (`ui/cmd/track_mixer.py`)

1. **`curve.apply_lfo <curve_id> shape=<pulse|tri|sine|saw_up|saw_down> [rate=1/1..1/32] [hz=<float>] [lo=<float>] [hi=<float>] [dur=<float>] [smooth_ms=4.0] [duty=0.5] [env=flat|fade_in|fade_out|swell]`**
   - 1-step atomic Undo; preserves curve `unit` & `target_param` (using `default_lfo_range_for_param` if `lo`/`hi` omitted).
2. **`track.add_lfo <track_id> channel=<key> param=<param> beat=<f> dur=<f> shape=<pulse|tri|sine|saw_up|saw_down> [rate=1/8] [hz=<f>] [lo=<f>] [hi=<f>] [smooth_ms=4.0] [duty=0.5] [env=flat] [lane=<id>] [label=<str>]`**
   - Atomic 1-step Undo (rolls back cleanly if the new automation block overlaps an existing same-(channel,param) automation).

---

## 4. Gesso UI (`ui/gesso/editors_extra.py`, `ui/gesso/handlers_mix.py`, `ui/gesso/auto_tools.py`)

1. **Curve Editor `∿ LFO` Strip** (directly below top preset toolbar at `y=122`, height `32 px`, shifting Breakpoint Canvas `gy` cleanly to `158.0`):
   - `cv_lfo_shape` dropdown (`Pulse`, `Tri`, `Sine`, `Saw ↑`, `Saw ↓`)
   - `cv_lfo_rate` dropdown (`1/1`, `1/2`, `1/4`, `1/8`, `1/16`, `1/32` with live Hz readout at current BPM!)
   - `cv_lfo_env` dropdown (`Flat`, `Fade In`, `Fade Out`, `Swell`)
   - `cv_lfo_lo` / `cv_lfo_hi` numeric text inputs (auto-synced when switching to a curve with a different parameter/unit!)
   - `btn_cv_lfo_smooth` de-click cycle button (`Soft 4ms` → `Smooth 12ms` → `Sharp 0ms`)
   - `btn_cv_lfo_apply` cyan **`∿ Apply LFO`** button
2. **Track Automation Inspector Shortcut (`ui/gesso/auto_tools.py`):**
   - Cyan **`∿ LFO`** button (`btn_tr_auto_lfo`) beside `✎ Curve` on any selected Track automation block, jumping directly to Curve Editor for immediate LFO shaping.

---

## 5. Worked Examples (`POS` / `NEG`)

- **`POS-01` (Soft-Edged `1/32` Pulse Growl & Zero Clicks):** `generate_lfo_points(8.0, shape="pulse", period_beats=0.125, low=-18.0, high=0.0, smooth_ms=4.0, bpm=89.0)` generates strictly monotonic `linear` trapezoid edges (`~4 ms` ramp) hitting both `0.0` and `-18.0`, while `smooth_ms=0.0` emits exact `step` transitions.
- **`POS-02` (Universal Parameter Support & 1-Step Undo):** `track.add_lfo` and `curve.apply_lfo` work on `gain_db`, `pan`, `send.s1`, `0:knob.cutoff`, and `bpm`, reverting completely in 1 `history.undo` step.
- **`POS-03` (Gesso Curve Editor `∿ LFO` Strip + Track Shortcut):** Clicking `∿ LFO` on a Track automation block opens Curve Editor with `∿ LFO` strip visible, no overlap/tofu at `1280×720` and `1024×720`, and clicking `∿ Apply LFO` populates the curve immediately.
- **`NEG-01` (Fail-Closed Validation):** Invalid `shape`, unknown `rate`, `hz <= 0` or `hz > 40`, `dur <= 0`, or overlapping `track.add_lfo` fail closed with zero orphan nodes or partial mutations.
