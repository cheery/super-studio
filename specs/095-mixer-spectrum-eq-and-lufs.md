# SPEC-095: Mixer Visual Spectrum Analyzer, EQ/HPF Curve Overlay & Live Master LUFS Meter (`WRK-105`)

- **Status:** Verified (shipped 2026-12-29)
- **Work Card:** `WRK-105`
- **Owner:** Core (`core/eq_curve.py`) + Native/Engine (`engine/native/studio_audio_slots.c`, `engine/live_audio.py`) + Gesso UI (`ui/gesso/mixer_visuals.py`, `ui/gesso/{track_mixer,zen_transport,handlers_mix}.py`, `ui/gesso_app.py`)

---

## 1. Problem & Goal

Mixing purely by ear without visual feedback makes it harder to spot sub-bass rumble (`< 60 Hz`), low-mid mud (`200–500 Hz`), harsh high buildup, or whether a song sits near the streaming loudness target (`-14 LUFS`) before running an offline bounce.

Super Studio's native C audio host (`studio_audio_slots.c` + `host.c`) already runs zero-GIL stereo playback, and the Mixer Console (`ui/gesso/track_mixer.py`) already has a 30 Hz zero-rebuild overlay (`live_transport`) and modular `hpf` + `eq3` FX chains (`engine/mixer_dsp.py`). This spec adds:
1. **Exact Analytical EQ/HPF Frequency Response Curve** (`core/eq_curve.py`, `G06`-clean pure stdlib) matching `engine/mixer_dsp.py`'s biquad filters to `< 0.05 dB`.
2. **Lock-Free 4096-Frame Master Analyzer Ring Buffer** in `studio_audio_slots.c` (zero `malloc`, zero locks on the audio thread) feeding a 30 Hz **32-Band Log-Spaced FFT Spectrum (`20 Hz – 20 kHz`)** with peak-hold markers and **ITU-R BS.1770-4 K-Weighted Live LUFS** (`Momentary 400 ms`, `Short-Term 3.0 s`, `Integrated` with `-70 LUFS` / `-10 LU` gating, and `Sample Peak dBFS`).
3. **Toggleable Mixer Visual Scope Deck (`∿ Scope`)** (`ui/gesso/mixer_visuals.py`) docking cleanly between the Console Strips and Bottom FX Rack: 32-band live FFT spectrum + overlaid EQ/HPF curve of the selected channel (or Master Bus) + right-side Live Master LUFS gauge with `Target LUFS` marker and `↺` Integrated reset button.

---

## 2. Pure-Stdlib EQ Transfer Curve (`core/eq_curve.py`, `G06`-clean)

- **Log-frequency mapping:** `freq_to_log_x(freq_hz, f_min=20.0, f_max=20000.0) -> float` in `[0.0, 1.0]` and inverse `log_x_to_freq(u, ...) -> float`.
- **Exact biquad evaluation:** `biquad_mag_db(b0, b1, b2, a1, a2, freq_hz, sr=48000) -> float` evaluating `20 * log10(|(b0 + b1*z^-1 + b2*z^-2) / (1 + a1*z^-1 + a2*z^-2)|)` at `z = e^{j * 2*pi*f/sr}`.
- **FX chain cascade:** `compute_fx_chain_eq_curve(modules, *, num_points=64, sr=48000, f_min=20.0, f_max=20000.0) -> EqCurveResult`:
  - Matches `engine/mixer_dsp.py` exactly:
    - `hpf` (`enabled=True`): 2nd-order Butterworth high-pass (`q=0.7071`) at `freq_hz`.
    - `eq3` (`enabled=True`): Low Shelf (`180 Hz`, `low_db`) + Peaking Mid (`1200 Hz`, `q=1.0`, `mid_db`) + High Shelf (`5500 Hz`, `high_db`).
  - Skips disabled (`enabled=False`) and non-EQ modules; sums dB responses across cascaded modules cleanly.
  - Emits labeled control anchor points (`anchors`: e.g. `HPF 75Hz`, `L +1.0`, `M -1.5`, `H +2.0`) for UI badges.
- **LUFS loudness color classifier:** `lufs_zone_color(lufs, target_lufs=-14.0) -> int`.

---

## 3. Lock-Free Native C Ring Tap & Live Spectrum / LUFS Tracker (`engine/`)

### C Audio Thread (`engine/native/studio_audio_slots.c`)
- Append 4 fields to `studio_control_block` (and matching `StudioControlBlock` in `engine/live_audio.py`):
  - `volatile uint32_t ana_cap;` (`4096` frames)
  - `volatile uint32_t ana_write;`
  - `float *ana_buf;` (pre-allocated once in `LiveAudioHost.__init__`, `4096 × 2` float32, `32 KB`)
  - `volatile int64_t ana_last_host_frame;`
- `studio_ana_capture(ctrl, out, n, is_mix)` mirrors `studio_rec_capture` with zero allocations and zero locks, overwriting the 1st crossfade sub-call when `is_mix && hf == ana_last_host_frame` so crossfaded blocks stay glitch-free.

### Python 30 Hz Poll-Thread Analyzer (`engine/live_audio.py::LiveSpectrumLufsTracker`)
- `ingest(stereo_new: np.ndarray, window_2048: np.ndarray)`:
  - **32-band log-spaced FFT (`20 Hz – 20 kHz`):** Hann-windowed `np.fft.rfft(mono_2048)` → RMS-pooled dBFS in `[-60.0, 0.0]` with smooth exponential smoothing (`attack=0.65`, `release=0.80`) and slow-decay peak hold (`-0.45 dB/frame`).
  - **ITU-R BS.1770-4 K-weighted LUFS:** Stateful 2-stage biquad K-weighting filter (`+4 dB` high-shelf @ `1681.97 Hz` + `38.14 Hz` RLB high-pass) accumulating `100 ms` stereo mean-square blocks:
    - `lufs_momentary`: 400 ms sliding window (`4` blocks)
    - `lufs_short`: 3.0 s sliding window (`30` blocks)
    - `lufs_integrated`: ITU-R BS.1770 dual-gated (`-70 LUFS` absolute, `-10 LU` relative) across the active measurement session
    - `peak_db`: current window sample peak in dBFS
- `LiveAudioHost.poll_meters()` includes `spectrum_db`, `spectrum_peak_db`, `lufs_momentary`, `lufs_short`, `lufs_integrated`, `peak_db`, and `LiveAudioHost.reset_lufs()` resets integrated loudness cleanly.

---

## 4. Mixer Visual Scope UI (`ui/gesso/mixer_visuals.py`, `GessoMixerVisualsMixin`)

- Mixer Topbar button **`∿ Scope`** (`btn_mix_scope`, ON by default) toggles the `104 px` Scope Deck cleanly between the Console Deck and Bottom FX Rack.
- **Left Scope Canvas (~75% width):**
  - Static base (`_render_mixer_scope_deck`): dark oscilloscope card with log-frequency grid lines (`60`, `125`, `250`, `500`, `1k`, `2k`, `4k`, `8k`, `16k`), `0 / ±6 / ±12 dB` grid, selected channel title (`Spectrum + EQ · <Channel>`), and the channel's glowing analytical **EQ + HPF curve** (continuous piecewise segments + translucent fill + active `HPF`/`L`/`M`/`H` pills).
  - Live 30 Hz overlay (`_draw_mixer_scope_overlay`, called inside `_build_transport_overlay()`): draws the 32-band real-time FFT spectrum bars (sub/bass indigo-blue → mid cyan-emerald → high sky/amber) + glowing peak-hold ticks directly behind/aligned with the EQ grid, with zero full-UI rebuilds!
- **Right Master LUFS Card (~25% width):**
  - Static shell with **`MASTER LOUDNESS`**, target readout (`Target -14.0`), `↺` reset button (`btn_mix_lufs_reset`), and horizontal `-30 .. -6 LUFS` gauge rail with crisp target tick.
  - Live 30 Hz overlay updates `S: -14.2 LUFS` (bold color-coded readout), `M`, `I`, `PK dB`, and the live animated loudness fill bar!

---

## 5. Worked Examples (`POS` / `NEG`)

- **POS-01 (Analytical EQ/HPF Accuracy):** `compute_fx_chain_eq_curve([{"type": "hpf", "enabled": True, "freq_hz": 100}, {"type": "eq3", "enabled": True, "low_db": 6.0, "mid_db": -6.0, "high_db": 4.0}])` evaluates to `~-3.0 dB` at `100 Hz` (HPF -3 dB point + low-shelf lift), `<= -18 dB` at `25 Hz`, `~-6.0 dB` at `1200 Hz`, and `~+4.0 dB` at `14 kHz`; setting `enabled=False` on both returns exact `0.0 dB` everywhere.
- **POS-02 (Native C Analyzer Ring + 1 kHz Sine FFT & LUFS):** Feeding a `-14.0 dBFS` `1000 Hz` stereo sine through `LiveAudioHost.fill()` (headless, no sound card) fills `ana_buf` with zero underruns, `poll_meters()["spectrum_db"]` peaks cleanly in the `1 kHz` band (`> -22 dBFS` vs `< -45 dBFS` at `60 Hz` and `10 kHz`), and `lufs_short` / `lufs_integrated` measure within `±1.5 LU` of `-14.0 LUFS` (`-14 dBFS` RMS sine @ `1 kHz` with K-weighting ~`-14 LUFS`); `reset_lufs()` clears integrated LUFS back to `-inf`/`-70.0`.
- **POS-03 (Headless Mixer UI + 30 Hz Overlay & `∿ Scope` Toggle):** Rendering Mixer View at `1280×720` with an active `HPF + EQ3` channel displays the Scope Deck, `btn_mix_scope`, `btn_mix_lufs_reset`, analytical EQ curve, and live overlay spectrum/LUFS with zero overlap or tofu boxes; clicking `btn_mix_scope` collapses the Scope Deck cleanly and re-clicking restores it.
- **NEG-01 (Silent / Idle Safety):** When transport is stopped and `ana_buf` is silent, `poll_meters()` never emits `NaN`/`Inf` in `spectrum_db` or `lufs_*` (clamped cleanly to `-60.0` / `-70.0`), and the EQ curve remains crisp and responsive when dragging FX sliders offline.
