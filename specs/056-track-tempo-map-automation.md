# SPEC-056: Track Tempo Map (`bpm` Automation Curve — Accelerando, Ritardando & Section Tempo Changes) (`WRK-063`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-063`
- **Owner:** Super Studio Core / Engine / Live Audio / Gesso UI
- **Invariants:** `G06-core-boundary` (pure stdlib `core/tempo_map.py`), `Trap T03` (live/offline timing parity), zero `v1` golden-fixture drift, zero overhead when no `("master", "bpm")` automation exists.

---

## 1. Problem & Goal

Previously, every Track evaluated clips and automation curves against one constant global `#project.bpm`. Composers wanting a musical *ritardando* into an ending, an *accelerando* buildup, or an abrupt tempo shift between sections had no canonical way to automate tempo on a Track.

This spec defines an exact closed-form `TempoMap` driven by standard `track.automations` entries targeting `channel="master", param="bpm"` (with `curve.points` specifying BPM values in `[20, 320]`, either `"linear"` ramps or `"step"` changes).

---

## 2. Pure Core Contract (`core/tempo_map.py`, Pure Stdlib — `G06` Clean)

- `TempoSegment(start_beat, end_beat, start_bpm, end_bpm, start_sec, end_sec)`
- `TempoMap`:
  - Constructed via `TempoMap.from_automation_segments(base_bpm, segments)`.
  - Clamps all BPM values into `[20.0, 320.0]`.
  - Piecewise exact closed-form integration of `dt/db = 60 / bpm(b)`:
    - Constant segment (`|bpm1 - bpm0| < 1e-6`): `dt = 60 * db / bpm0`, inverse `db = dt * bpm0 / 60`.
    - Linear ramp (`bpm0 -> bpm1` over `db`): `dt = (60 * db / (bpm1 - bpm0)) * ln(bpm1 / bpm0)`, inverse `bpm(t) = bpm0 * exp(dt * (bpm1 - bpm0) / (60 * db))`, `db = (bpm(t) - bpm0) * db / (bpm1 - bpm0)`.
  - Guarantees strict monotonicity and round-trip invertibility: `abs(tm.sec_to_beat(tm.beat_to_sec(b)) - b) < 1e-8` for all `b >= 0`.
  - Terminal latching: past the final curve point, holds the final BPM cleanly (matching `BUG-034` terminal automation latching).
  - When no `("master", "bpm")` segments exist, `tm.is_constant == True` and `beat_to_sec(b) == b * 60 / base_bpm` with zero overhead.

---

## 3. Engine & Live Playback Integration

1. **`engine/mixer_dsp.py::evaluate_automation_samples(..., tempo_map=...)`:** When `tempo_map` is non-constant, maps sample times `t` to beats via `tempo_map.sec_to_beat` so all `gain_db`, `pan`, and `knob.*` curves stay beat-locked during tempo ramps.
2. **`engine/wasm_synth_engine.py`:** When `params["tempo_map"]` is passed (with `tempo_map_offset_beat`), maps every note's start/end beats directly through `tempo_map.beat_to_sec(offset + b) - tempo_map.beat_to_sec(offset)` so WASM synths render notes directly at the exact accelerating/decelerating tempo with zero pitch/stretch artifacts.
3. **`engine/runner_mix.py` & `ui/gesso/audio.py`:**
   - Build `tempo_map = TempoMap.from_automation_segments(bpm, auto_by_target.get(("master", "bpm"), ()))`.
   - Place every clip at `tempo_map.beat_to_sec(clip.start_beat) - eff_lead`.
   - Re-synthesize WASM clips natively through `render_automated_wasm_clip_audio(..., tempo_map=tempo_map)`.
   - Compute Track duration via `tempo_map.beat_to_sec(total_beats)` and drive live playhead via `tempo_map.sec_to_beat(pos_sec)` in `ui/gesso/audio.py::_build_transport_overlay()`.

---

## 4. Worked Examples (`POS` / `NEG`)

- **POS-01 (Closed-Form Invertibility & Accelerando Math):** A linear ramp from `60 BPM` (beat 0) to `120 BPM` (beat 4) has exact duration `60 * 4 / 60 * ln(2) = 4 * ln(2) ≈ 2.7725887 s` (not `3.0 s` linear average!), `bpm_at_beat(2.0) == 90.0`, and `sec_to_beat(beat_to_sec(b)) == b` within `1e-9`.
- **POS-02 (Audible Accelerando & Ritardando in WASM Track Bounce + Live Play):** A 4-bar Acid/Moog pulse with a `master.bpm` curve sweeping `90 BPM -> 160 BPM` (beats 0–8) then `160 BPM -> 75 BPM` (beats 8–16) renders cleanly in both offline `track.render` and live `_sync_audio_for_track` with total duration matching `tempo_map.beat_to_sec(16.0)` and onset inter-beat intervals measurably shrinking in Bar 2 and widening in Bar 4.
- **NEG-01 (Extreme / Zero BPM Clamping & Constant Parity):** Curves with `0` or `-50` BPM clamp safely to `20.0 BPM` (never dividing by zero or producing `NaN`/`inf`); tracks without `master.bpm` produce bit-identical `beat_to_sec` and `v1` golden-fixture hashes.
