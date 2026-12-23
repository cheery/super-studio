# SPEC-045 — Mixer Master A/B Monitoring Modes (`Mono` & `Laptop Sim`) (`WRK-052`)

- **Status:** Verified (shipped)
- **Work Card:** `WRK-052`
- **Owner Seams:** `engine/native/studio_audio_slots.c`, `engine/live_audio.py`, `ui/cmd/track_mixer.py`, `ui/gesso/track_mixer.py`, `ui/gesso/handlers_mix.py`, `ui/gesso_app.py`

## 1. Problem & Goal

Mixing on headphones or full-range monitors easily hides upper-bass masking (`150–400 Hz`), stereo phase cancellation, and `2–6 kHz` vocal/shimmer harshness that immediately jump out on small laptop speakers. Musicians need instant, zero-latency, non-destructive A/B monitoring switches (`Mono` and `Laptop`) right on the Mixer Master strip that affect **live playback monitoring only** — never mutating the Provenance DAG and never baking into offline bounces or exports.

## 2. Contracts & Invariants

### 2.1 Zero-GIL Native C Monitor DSP (`engine/native/studio_audio_slots.c`)
- Extend `studio_control_block` with two lock-free flags (mirrored identically in `engine/live_audio.py::StudioControlBlock` and ABI-size-checked at library load):
  - `volatile int32_t mon_mono;` (`0` = stereo, `1` = mono sum `m = 0.5 * (L + R)` to both channels)
  - `volatile int32_t mon_laptop;` (`0` = flat full-range, `1` = small laptop speaker acoustic simulation)
- **Laptop Sim 3-Stage Biquad Cascade (RBJ Audio EQ Cookbook, computed for active `sample_rate` in `studio_slot_new()`):**
  1. 2nd-order Butterworth HPF @ `220 Hz` (`Q = 0.7071`) — rolls off sub-bass & low-end that laptop drivers cannot reproduce (`>= 12 dB` attenuation at `80 Hz`).
  2. High-Shelf Presence Boost `+4.5 dB` @ `2500 Hz` (`Q = 0.7071`) — exposes `2–6 kHz` harshness & midrange masking.
  3. 2nd-order Butterworth LPF @ `11000 Hz` (`Q = 0.7071`) — tames top-octave air beyond small laptop tweeters.
- **Click-Free & Anti-Denormal Safety (`Trap T03`):**
  - Smooth wet/dry crossfade (`mon_mono_smooth`, `mon_laptop_smooth` via 5 ms one-pole smoother `k_sm`) so toggling `Mono` or `Laptop` mid-playback produces zero step clicks.
  - Flush biquad state registers (`|z| < 1e-25 -> 0.0`) on every sample to eliminate x86 subnormal stalls.
  - Applied linearly per slot before `soft_limit` accumulation so `T(a + b) = T(a) + T(b)` holds seamlessly across 40 ms crossfades.

### 2.2 Python Live Audio API (`engine/live_audio.py`)
- `LiveAudioEngine.set_monitor_mode(*, mono: bool | None = None, laptop: bool | None = None) -> tuple[bool, bool]`
- Properties `monitor_mono -> bool` and `monitor_laptop -> bool`.
- Defaults to `(False, False)` (flat full-range stereo).

### 2.3 Non-Destructive Bounce Invariant
- `mixer.monitor` is strictly monitoring-only:
  - Does NOT mutate any DAG node, does NOT mark any node `STALE`, and does NOT record an Undo step.
  - Offline `mixer.bounce`, `track.bounce`, `export.master`, and `project.export` MUST produce bit-identical audio regardless of `Mono`/`Laptop` state.

### 2.4 CommandBus & Gesso Mixer UI
- Command: `mixer.monitor [mono=true|false|toggle] [laptop=true|false|toggle] | off`
- Mixer Master Strip (`ui/gesso/track_mixer.py`):
  - Two side-by-side toggle pills under the Master dB readout: `btn_mon_mono` (`Mono`) and `btn_mon_laptop` (`Laptop`), highlighted in bright amber (`0xF59E0B`) when active.
  - Active monitoring reminder badge in Mixer header (`MON: MONO`, `MON: LAPTOP`, or `MON: MONO+LAPTOP`) whenever either mode is enabled.

## 3. Worked Examples (`POS` / `NEG`)

### POS-01: `Mono` Sums L+R Identically & Collapses Hard-Panned Stereo
- Feed a hard-left `440 Hz` sine (`L=0.5, R=0.0`) through `LiveAudioEngine.fill()` with `mono=True`: `L` and `R` output become identical (`max |L - R| < 1e-5`) at half amplitude (`~0.25`), and out-of-phase L/R (`L=+s, R=-s`) cancels to near silence (`RMS < -60 dB`).

### POS-02: `Laptop Sim` Attenuates Sub-Bass (`80 Hz`) & Emphasizes Presence (`3.5 kHz`)
- Compare steady-state RMS of `80 Hz`, `1000 Hz`, and `3500 Hz` sine tones through `LiveAudioEngine.fill()` with `laptop=False` vs `laptop=True`:
  - `80 Hz` drops by `>= 12 dB` (`220 Hz` 2nd-order HPF).
  - `3500 Hz` rises by `+2.5 .. +5.5 dB` relative to `1000 Hz` (`2.5 kHz` presence shelf).
  - Click-free mid-stream toggle (`laptop: False -> True`) shows zero NaN/Inf and bounded sample-to-sample slew.

### POS-03: Offline Bounce & Export Remain Bit-Exact Unchanged
- Enable `mixer.monitor mono=true laptop=true`, then run `project.export mode=wav`: exported WAV matches the flat-stereo export bit-for-bit (`max_abs_diff == 0.0`) and DAG version/hashes are untouched.

### POS-04: Gesso Mixer Master Strip Toggle Buttons & Visual Badge
- Clicking `btn_mon_mono` and `btn_mon_laptop` in headless Gesso toggles live `audio.monitor_mono` / `audio.monitor_laptop`, displays the amber monitoring badge, and renders cleanly with zero overlap.

### NEG-01: Invalid `mixer.monitor` Arguments Fail Closed
- Running `mixer.monitor bogus` or `mixer.monitor mono=maybe` returns `ok=False` without altering current monitor state.
