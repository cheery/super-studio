# SPEC-055: Continuous WASM Synth & WASM FX Knob Automation Curves (`WRK-062`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-062`
- **Owner:** Super Studio Engine / Live Audio / Gesso UI
- **Invariants:** `Trap T03` (identical live playback & offline bounce DSP), `G06-core-boundary`, zero `v1` golden-fixture drift, zero overhead when no knob curves are attached.

---

## 1. Problem & Goal

Super Studio's `track.automations` previously evaluated only `gain_db` and `pan` curves, while WASM synth knobs (`gestate_acid_303_v1` `cutoff`/`resonance`, `gestate_hull_tear_v1` `tear`/`shriek`) and WASM FX knobs (`gestate_tape_memory_v1` `warp`/`wet`, `gestate_chalk_bow_v1` `pressure`) remained fixed at a single static value across a clip or channel — even after `WRK-057` began recording hardware MIDI CC sweeps for those exact targets into canonical `curve` nodes.

This spec wires 64-frame (`1.33 ms`) continuous knob automation directly into V8's `engine/wasm_worker.mjs` for **both** WASM Audio FX and WASM Synth rendering, with 100% live-to-offline parity.

---

## 2. Canonical Automation Addressing

1. **WASM Audio FX Knob Automation (`track.automations`):**
   - Matches either:
     - `channel = "fx:<fx_chain_id>"`, `param = "<mod_idx>:knob.<knob_id>"` (exact format written by `WRK-057` `midi.cc_rec_stop`!), OR
     - `channel = "<channel_key>"` (or `"master"`), `param = "<mod_idx>:knob.<knob_id>"` or `"fx.<mod_idx>.knob.<knob_id>"`.
   - Curve values are clamped to each cartridge knob's `[min_val, max_val]`, evaluated at `64`-frame (`1.33 ms`) intervals across the FX stage's active span, and forwarded as `stage["slot_changes"] = [[rel_frame, slot_idx, value], ...]` into `engine/wasm_worker.mjs::_runAudioFxStage()`.
2. **WASM Synth Knob Automation:**
   - Supported via **both**:
     - Direct render parameter `params["knob_curves"] = {knob_id: [(start_beat, dur_beats, points), ...]}` (or `{knob_id: points}`), AND
     - Track-level `track.automations` targeting `channel = "voice:<voice_id>"` or `channel = "<channel_key>"` with `param = "knob.<knob_id>"` (exact format written by `WRK-057` `midi.cc_rec_stop`!): when a Track contains `knob.<id>` automations intersecting a `wasm_synth` clip, both `runner_mix.py` (offline bounce) and `ui/gesso/audio.py` (live Track playback, cached by curve content hash!) re-synthesize that clip with the exact local beat-shifted `knob_curves`!
   - For `voice_bank` synths: merged chronologically into `job["slot_changes"]` at `block_frames = 64` resolution.
   - For `monophonic` synths: written per block into `slot_frames[:, kdef.slot]`.
3. **Curve Editor Domain (`ui/gesso/editors_extra.py`):**
   - Recognizes `knob.*` / `*:knob.*` (`[0.0, 1.0]` default) so composers can hand-draw or fine-tune any recorded WASM synth or FX knob curve visually in the GPU Curve Editor.

---

## 3. Worked Examples (`POS` / `NEG`)

- **POS-01 (WASM FX Wet/Warp Sweep):** A `gestate_tape_memory_v1` or `gestate_chalk_bow_v1` module on `ch_piano` has a `curve` sweeping `0:knob.wet` from `0.0` (beats 0–4) to `1.0` (beats 4–8). Offline `render_track_against_mixer` AND live `_sync_audio_for_track` both keep beats 0–4 dry and bloom full wet FX on beats 4–8 with matching spectral energy (`max_abs_diff < 1e-3`).
- **POS-02 (Acid 303 Cutoff Filter Sweep):** A 4-bar `gestate_acid_303_v1` clip driven by a `curve` sweeping `knob.cutoff` from `0.08` → `0.95` shows dramatic spectral brightening (high-frequency > 2 kHz energy rises > `8×` from Bar 1 to Bar 4) with zero clicks or non-finite samples, working identically whether passed directly via `knob_curves` OR attached as a `track.automations` `voice:<id>` / `<ch_key>` curve!
- **POS-03 (End-to-End MIDI CC → Curve → Automated Playback):** Recording a hardware `CC 74` sweep bound to `Acid 303` `knob.cutoff` via `midi.cc_rec_start` / `midi.cc_rec_stop` immediately produces an audible cutoff sweep on Track bounce and live playback.
- **NEG-01 (Out-of-Range & Unknown Knobs Safe):** Curve values outside `[min_val, max_val]` clamp cleanly to cartridge bounds; unknown knob names or non-`wasm_fx` indices are ignored without crashing; zero `v1` golden fixtures drift.
