# Spec 013: Portable WASM Gesture-Controlled Synth Cartridges (`WRK-014`)

**Status:** Verified (shipped)

> **Status:** Spec ready (`2026-12-20`).
> **Goal:** Let any synthesizer compiled to WebAssembly — starting natively with **Gestate** (`gestate/audiowasm.py`) and open to Rust/C/Zig/Faust — run as a portable, safely shareable **`~15 KB` Super-Instrument Cartridge** inside Super Studio, driven by our Neural Expressive Gesture Controller (`super-studio-gesture/v1` and future `v2/v3` expressive extensions) both **offline (`WasmSynthEngine`, `< 50 ms`)** and **live in the browser (`AudioWorklet`, 0-latency)**!

---

## 1. Design Principles

1. **Zero-Modification Gestate WASM ABI Compatibility:**
   Directly execute the exact `.wasm` binary emitted by `gestate/audiowasm.py` (`render_block(state_ptr, out_ptr, want_frames, slots_ptr)`, `__heap_base` layout, `f64` interleaved samples, 9 pure math `env.*` imports) — bit-identical between Gestate, Super Studio's offline renderer, and Super Studio's browser `AudioWorklet`.
2. **Forward-Compatible Named Channel Binding (Built for Future Gesture Controller Growth):**
   As `GestureController` evolves (`v1` → `v2/v3` adding richer expressive channels such as `vibrato_depth`, `bow_position`, `breath_pressure`, `timbre_grit`, `rubato_offset`, `sustain_pedal`, or polyphonic per-note MPE streams), cartridges MUST NEVER hardcode positional channel indices. Instead, every WASM control slot binds to a **named semantic channel** with explicit fallback `default` and range mapping.
3. **100% Safe, Zero-Install Sharing:**
   A cartridge is just two tiny files (`cartridge.json` + `synth.wasm`, typically `5–30 KB`, optionally bundled with `source.ges` for remixing). Recipients need **no** LLVM, Rust, Gestate, or Python DSP packages — and WASM runs strictly sandboxed (pure math imports only, memory cap `<= 32 MB`, bounded block budget).
4. **Provenance-First:**
   A `WasmSynthEngine` `Realization` hashes `(phrase_hash, bpm, key, wasm_sha256, cartridge_json_sha256, gesture_model_ref, gesture_style, intensity, knob_values, seed)` so editing any note, knob, gesture seed, or `.wasm` binary triggers exact transitive staleness in Super Studio's DAG.

---

## 2. Cartridge Package Layout (`super-studio-wasm-cartridge/v1`)

Stored in `<repo>/models/wasm/<cartridge_id>/` or `~/super-studio-models/wasm/<cartridge_id>/` (and shareable as a single `.sswasm.zip` archive):

```text
models/wasm/gestate_violin_v1/
├── cartridge.json   # Self-describing manifest, ABI layout, named gesture bindings & user knobs
├── synth.wasm       # Compiled WebAssembly module (~5-30 KB, Gestate audiowasm ABI)
└── source.ges       # (Optional) Original Gestate source for inspection & remixing
```

### Canonical `cartridge.json` Schema

```json
{
  "format": "super-studio-wasm-cartridge/v1",
  "id": "gestate_violin_v1",
  "name": "Gestate Concert Violin",
  "author": "henrituhola",
  "license": "cc-by-nc-sa-4.0",
  "version": "1.0.0",
  "default_gesture_style": "bowed_strings",
  "default_tail_sec": 1.6,
  "wasm": {
    "file": "synth.wasm",
    "sha256": "<64-hex>",
    "abi": "gestate-render-block-v1",
    "sample_rate": 48000,
    "channels": 1,
    "state_bytes": 4096,
    "slot_count": 8,
    "imports": ["exp", "log", "sin", "cos", "pow", "fmax", "fmin", "floor", "sqrt"]
  },
  "gesture_bindings": [
    { "slot": 0, "source": "derived.f0_hz",           "default": 440.0, "min": 20.0, "max": 8000.0 },
    { "slot": 1, "source": "gesture.amplitude",       "default": 0.0,   "min": 0.0,  "max": 1.0 },
    { "slot": 2, "source": "gesture.brightness",      "default": 0.5,   "min": 0.0,  "max": 1.0 },
    { "slot": 3, "source": "gesture.noisiness",       "default": 0.1,   "min": 0.0,  "max": 1.0 },
    { "slot": 4, "source": "gesture.onset_impulse",   "default": 0.0,   "min": 0.0,  "max": 1.0 },
    { "slot": 5, "source": "gesture.voicing",         "default": 0.0,   "min": 0.0,  "max": 1.0 },
    { "slot": 6, "source": "gesture.bow_position",    "default": 0.5,   "min": 0.0,  "max": 1.0, "optional": true }
  ],
  "knobs": [
    { "slot": 7, "id": "body_warmth", "label": "Body Warmth", "default": 0.65, "min": 0.0, "max": 1.0, "step": 0.01, "curve": "linear" }
  ],
  "polyphony": {
    "mode": "monophonic",
    "banks": {}
  }
}
```

### Forward-Compatible Resolution Rules (Gesture Evolution Contract)

1. **Source namespaces:**
   - `gesture.<name>`: any continuous 100 Hz channel in `GestureStream.frames` (`pitch_dev_cents`, `amplitude`, `brightness`, `noisiness`, `onset_impulse`, `voicing`, plus any future `v2/v3` channels like `bow_position`, `breath_pressure`, `timbre_grit`, `vibrato_depth`, `sustain_pedal`).
   - `derived.<name>`: `f0_hz`, `nominal_midi`, `gate` (`1.0` where `voicing >= 0.25` else `0.0`), `time_sec`, `beat`.
   - `knob.<id>`: user-tweaked static or automated parameter value from `Voice.default_params["knobs"]`.
2. **Optional value mapping per binding:**
   `mapped = clamp(raw * scale + offset, min, max)` (defaults: `scale=1.0`, `offset=0.0`); if `curve == "exp"` and `min > 0`, maps normalized `[0, 1]` via `min * (max / min) ** raw` (ideal for filter cutoff Hz!).
3. **Version skew safety:**
   - **Newer Gesture Controller (`v2` emits extra channels) + Older Cartridge (`v1`):** Extra channels are silently ignored; cartridge runs identically.
   - **Older Gesture Controller (`v1` emits 6 channels) + Newer Cartridge (binds `gesture.bow_position` with `optional: true`):** Host fills `slot` with `binding.default` (`0.5`) and records `missing_optional_channels: ["bow_position"]` in `Realization.metrics` — never errors!
   - **Missing required binding (`optional: false` and missing from stream):** Host raises explicit `GestureCompatibilityError` naming the missing channel so broken wiring fails loudly, never silently.
4. **Future Polyphonic Support (`polyphony.mode == "voice_bank"`):**
   Mirrors Gestate's `online-worklet.js` `banks` layout (`[[gate_slot, key_slot, vel_slot, ...extra_gesture_slots], ...]`) so polyphonic Gestate synths (`blues.ges`, `chopin.ges`, chord pads) plug into the exact same cartridge manifest without a schema rewrite!

---

## 3. Execution Architecture (Dual Host, Single `.wasm`)

### A. Offline Engine (`engine/wasm_synth_engine.py` + `engine/wasm_worker.mjs`)

Implements Super Studio's standard `AudioEngine` protocol (`engine_id = "wasm_synth"`):
1. **Stage 1 (Expressive Gesture Generation):**
   - Calls `GestureController.generate(notes, duration_sec=core_dur + tail_sec, style=style, intensity=intensity, expression_strength=expr_str, seed=seed)` → 100 Hz `GestureStream` (`~238 ms` on Arc XPU / `< 2.5 s` CPU, or `physics_fallback` if requested).
   - Stores optional `gesture_sha256` metadata on the `Realization` so users can also inspect or export the exact generated `.gesture.json` / `.csv`!
2. **Stage 2 (Sub-Block WASM Synthesis — Zero External Python Deps!):**
   - Persistent warm Node.js worker (`engine/wasm_worker.mjs`, using V8's built-in `WebAssembly.Instance` — identical to browser execution; optional `wasmtime` backend if installed).
   - Allocates Gestate's exact linear memory layout at `__heap_base`:
     - `state_ptr = heap` (zeroed `state_bytes`)
     - `out_ptr = heap + state_bytes` (`8 * quantum * channels` bytes, `f64`)
     - `slots_ptr = out_ptr + 8 * quantum * channels` (`8 * slot_count` bytes, `f64`)
   - Renders in **`quantum = 64` frames (`1.33 ms` @ 48 kHz)** sub-blocks, linearly interpolating 100 Hz gesture samples at each sub-block midpoint so `f0_hz` vibrato and `amplitude` swells are completely zipper-free.
   - Enforces safety limits: `memory <= 32 MB`, `total_frames <= 48000 * 180` (3 min cap per clip), NaN/Inf sanitization, and gentle 15 ms tail fade-out.
   - Converts mono/stereo `f64` → stereo `f32` WAV written directly to `AudioBlobStore`.

### B. Live Browser Audition (`ui/static/wasm-worklet.js`)

- Endpoint `GET /api/wasm-cartridges` lists discovered cartridges (`models/wasm/*` + `~/super-studio-models/wasm/*`).
- Endpoint `GET /api/wasm-cartridges/<id>/module.wasm` streams the binary with `application/wasm`.
- Endpoint `POST /api/wasm-cartridges/upload` allows 1-click drag-and-drop import of shared `.sswasm.zip` bundles (mirroring `+ Upload WAV/FLAC` in the Voices lens!).
- Inside Lens 4 (**Voices / Super-Instruments**), selecting `engine_id = "wasm_synth"` shows:
  - **Cartridge Picker** + **+ Import `.sswasm`** button,
  - **Gesture Style** (`bowed_strings`, `woodwind`, `brass`, `vocal`, `plucked_guitar`, `keyboard_synth`) + **Intensity** & **Expression** sliders,
  - **Dynamic Knob Strip** auto-generated from `cartridge.json`'s `knobs[]` array!

### C. Gestate Export Helper (`tools/export_gestate_cartridge.py`)

One-command converter from any Gestate `.ges` instrument file declaring gesture knobs (`knob gHz ...`, `knob gAmp ...`, `knob gBright ...`, `knob gNoise ...`, `knob gOnset ...`, `knob gVoicing ...`) straight into a ready-to-share `models/wasm/<name>/` cartridge via `gestate.audiowasm.build(...)`!

---

## 4. Worked Examples (POS & NEG)

### Example 1 (POS): Gestate Violin Cartridge Driven by `GestureController v1`
- Cartridge: `gestate_violin_v1` (`channels=1`, `sample_rate=48000`, `slot_count=8`, binds `derived.f0_hz`, `gesture.amplitude`, `gesture.brightness`, `gesture.noisiness`, `gesture.onset_impulse`, `gesture.voicing`, optional `gesture.bow_position` default `0.5`, plus user knob `body_warmth = 0.65`).
- Input: 4-bar `Phrase` (`A4, C#5, E5, A4`, `8.0 s`, `tail_sec = 1.6 s`).
- Execution:
  1. `GestureController v1` outputs `960` frames @ 100 Hz (`9.6 s`).
  2. Host maps slots `0..5` from `GestureStream`, fills optional slot `6` (`bow_position`) with default `0.5` (recording `missing_optional_channels: ["bow_position"]`), sets slot `7` to `0.65`.
  3. `wasm_worker.mjs` steps `render_block` in 64-frame blocks (`7,200` calls, `< 45 ms`), producing clean finite `48 kHz` stereo audio with `tail_sec = 1.6` ring-out and `oct_fold > 0.90`.

### Example 2 (NEG): Security, Missing Required Channel & NaN Guard
- Cartridge declares an unsupported host import `env.fetch_url`: loader rejects immediately with `UnsafeWasmImportError` before `WebAssembly.Instance` is created.
- Cartridge binds slot `4` to `"source": "gesture.fictional_channel", "optional": false`: host raises `GestureCompatibilityError("Required gesture channel 'fictional_channel' not provided by stream")` before launching WASM.
- Buggy `.wasm` emits `NaN` or `1e9` on sample 500: host hard-clamps `[-4.0, 4.0]`, zeroes `NaN`, and flags `metrics.wasm_nonfinite_samples > 0` loudly in the render report.

---

## 5. Verification Plan (When Implemented)

1. Pure-Python/Node offline tests (`tests/test_wasm_cartridge.py`):
   - Manifest validation, named channel binding, `exp`/`linear` scaling, optional fallback vs. required error (`GestureCompatibilityError`), and disallowed import rejection (`UnsafeWasmImportError`).
   - End-to-end render of a tiny synthetic `.wasm` test oscillator (compiled or hand-assembled ~120-byte WAT) through `engine/wasm_worker.mjs` + `WasmSynthEngine` + `StudioRunner` idempotent caching & stale propagation on knob edit.
2. Live Gestate round-trip verification:
   - Export `violin.ges` → `models/wasm/gestate_violin_v1/` via `tools/export_gestate_cartridge.py`, render in Super Studio alongside `SVS 2.0` + `Stem Synth v1`, and ear-verify bit-exact timbre parity with `gestate.audioperform`!
