# Spec 033: Portable Gestate WASM Audio FX Cartridges (`WRK-037`)

**Status:** Verified (shipped)

> **Status:** Spec ready (`2026-12-22`).
> **Goal:** Enable Gestate physical-modeling DSP programs (`allpass`, `damped`, `resonate`, `slide`, `wrapFold`, `softClip`, SVFs) to compile into tiny, sandboxed, portable audio-in → audio-out `.wasm` effect cartridges (`super-studio-wasm-fx/v1`) that plug directly into Super Studio's `fx_chain` nodes, offline `engine/mixer_dsp.py` bounces, and live Mixer FX Rack with dynamic manifest-driven knobs.

---

## 1. Design Principles

1. **Zero-Dependency Sandboxed Execution (Identical Security Model to `SPEC-013`):**
   Every `.wasm` FX binary is validated BEFORE instantiation by Super Studio's pure-Python LEB128 import inspector (`validate_wasm_imports`) restricting imports strictly to `env.{exp, log, sin, cos, pow, fmax, fmin, floor, sqrt}` (zero filesystem, network, clock, or WASI imports), capped at 16 MB binary / 32 MB linear memory, and guarded against `NaN`/`Inf` blowups (`CLAMP_LIMIT = 4.0`).
2. **Audio-In → Audio-Out ABI Over Native Gestate `render_block` (`gestate-fx-block-v1`):**
   A Gestate `.ges` FX program declares stereo (or mono) audio inputs as standard named `Chan Float` control signals (`inL`, `inR`) and user parameters as named `Chan Float` knobs (`wet`, `decay`, `shimmer`, `rate`, `depth`, …). Gestate compiles it unmodified via `audiowasm.build` into `fx.wasm`. `engine/wasm_worker.mjs` executes `mode: "audio_fx"` over raw interleaved `float32` PCM files (zero JSON sample overhead), feeding `inL`/`inR` per sample into `render_block(state, out, 1, slots)` inside V8 JIT and appending `tail_sec` silence when `extend_tail=True`.
3. **First-Class `wasm_fx` Module Inside Canonical `fx_chain` Nodes (`core/kinds.py`):**
   - `_VALID_FX_TYPES` adds `"wasm_fx"`.
   - Canonical module payload:
     ```json
     {
       "type": "wasm_fx",
       "enabled": true,
       "cartridge_id": "gestate_shimmer_reverb_v1",
       "knobs": {"wet": 0.32, "decay": 0.62, "shimmer": 0.38, "tone": 0.60}
     }
     ```
   - `core/` stays 100% pure stdlib (`G06-core-boundary` clean) — no disk/WASM/NumPy imports in `core/`.
4. **Full Offline + Live WYSIWYG Parity:**
   Because both offline renders (`render_track_against_mixer`, `bounce_mix_board`, `apply_fx_chain`, `export.master`) and live Track/Mixer preview (`GessoStudioApp._sync_audio_for_track()` with `_live_fx_cache`) execute `engine/mixer_dsp.py::process_fx_chain()`, adding `wasm_fx` inside `process_fx_chain()` automatically delivers bit-identical WYSIWYG audio in live playback AND exported WAVs!

---

## 2. Manifest Format (`super-studio-wasm-fx/v1`)

Each cartridge lives in `models/wasm_fx/<id>/` (with optional shareable `<id>.sswasmfx.zip`):
- `cartridge.json`
- `fx.wasm`
- `source.ges`

```json
{
  "format": "super-studio-wasm-fx/v1",
  "id": "gestate_shimmer_reverb_v1",
  "name": "Shimmer Hall",
  "category": "reverb",
  "author": "henrituhola",
  "license": "cc-by-nc-sa-4.0",
  "version": "1.0.0",
  "default_tail_sec": 2.4,
  "wasm": {
    "file": "fx.wasm",
    "sha256": "<hex>",
    "abi": "gestate-fx-block-v1",
    "sample_rate": 48000,
    "in_channels": 2,
    "out_channels": 2,
    "in_l_slot": 0,
    "in_r_slot": 1,
    "state_bytes": 16384,
    "slot_count": 6,
    "slot_types": ["Float", "Float", "Float", "Float", "Float", "Float"],
    "imports": ["exp", "sin", "cos"]
  },
  "knobs": [
    {"slot": 2, "id": "wet", "label": "Wet", "default": 0.32, "min": 0.0, "max": 1.0, "step": 0.05, "curve": "linear", "type": "Float"}
  ]
}
```

### Validation Rules (`engine/wasm_fx.py`)
- Rejects wrong `format`, unsafe `id`, missing `fx.wasm`, SHA-256 mismatch, disallowed WASM imports (`UnsafeWasmImportError`), `in_l_slot` out of `[0, slot_count)`, or invalid knob slot indices.

---

## 3. Starter Physical-Modeling FX Cartridges (`models/wasm_fx/`)

Exported via `tools/export_gestate_fx.py`:
1. **`gestate_shimmer_reverb_v1` ("Shimmer Hall")** — Stereo Schroeder `allpass` diffuser + 4 prime `damped` hall loops + nonlinear octave shimmer (`wrapFold` + `bandpassSvf`) (`wet`, `decay`, `shimmer`, `tone`).
2. **`gestate_spring_tank_v1` ("Spring Tank")** — Vintage dispersive spring tank (`allpass` metallic chirp cascade + twin cross-coupled `damped` spring coils + `softClip` tube tank driver) (`wet`, `dwell`, `boing`, `tone`).
3. **`gestate_tape_chorus_v1` ("Tape Chorus")** — Quadrature-LFO stereo variable-length `slide` tape chorus/flanger + warm `softClip` saturation & feedback (`wet`, `rate`, `depth`, `feedback`).
4. **`gestate_resonator_sat_v1` ("Comb & Sat")** — Stereo modal body resonator (`damped` short cavities + `wrapFold`/`softClip` analog wavefolder saturation + stereo width) (`wet`, `drive`, `resonance`, `width`).

---

## 4. CommandBus & Gesso Mixer FX Rack Contract

### `ui/commands.py`
- `fx.add <chain_id> wasm_fx [cartridge=<id>]` (and shortcut `fx.add <chain_id> wasm_fx:<id>`): appends a `wasm_fx` module pre-populated with that cartridge's default `knobs`.
- `fx.set <chain_id> index=<int> param=cartridge_id value=<id>`: switches the cartridge in-place and resets `knobs` to the new cartridge's defaults.
- `fx.set <chain_id> index=<int> param=knob.<knob_id> value=<float>`: updates and clamps a single cartridge knob in `mod["knobs"][knob_id]`.

### `ui/gesso_app.py` (Bottom Horizontal FX Rack)
- `+ FX` selector lists built-in FX (`HPF`, `EQ3`, …, `LIMITER`) AND every discovered WASM FX cartridge (`⚡ Shimmer Hall`, `⚡ Spring Tank`, `⚡ Tape Chorus`, `⚡ Comb & Sat`).
- `wasm_fx` card renders with a distinct violet-accented header (`⚡ <Cartridge Name>`), `<`/`>`/`ON`/`×` controls, an inline cartridge switcher dropdown, and up to 4 dynamic manifest-driven knob rows (`Label val` + `−`/`+` buttons stepping by `knob.step` with live hot-swap playback!).

---

## 5. Worked Examples (POS & NEG)

### Example 1 (POS): Adding `Shimmer Hall` to a Channel FX Chain, Tweaking Knobs & Processing Audio
- Add `wasm_fx` module `gestate_shimmer_reverb_v1` via `fx.add fx_piano wasm_fx cartridge=gestate_shimmer_reverb_v1`.
- Update knob via `fx.set fx_piano index=3 param=knob.shimmer value=0.75`.
- Run `process_fx_chain(dry_sine_48k, 48000, modules, extend_tail=True)`:
  - Output is finite (`0` NaN/Inf), extended by reverb tail (`len(out) > len(dry)`), and audibly differs from dry input (`RMS(out[:len(dry)] - dry) > 1e-3`) while tail energy decays cleanly.

### Example 2 (NEG): Unsafe WASM Import & Missing `cartridge_id`
- Attempting to load a `super-studio-wasm-fx/v1` cartridge whose `.wasm` imports `wasi_snapshot_preview1.fd_write` raises `UnsafeWasmImportError` before V8 instantiation.
- Normalizing `fx_chain` with `{"type": "wasm_fx", "cartridge_id": ""}` raises `PayloadValidationError`.

---

## 6. Verification Plan

1. Compile & verify all 4 starter `.ges` FX cartridges in `models/wasm_fx/` via `tools/export_gestate_fx.py --zip`.
2. `tests/test_wasm_fx.py`:
   - Tests manifest validation, SHA-256 verification, `UnsafeWasmImportError` rejection on malicious `.wasm`, `PayloadValidationError` on empty `cartridge_id`.
   - Runs all 4 real compiled WASM FX cartridges through `process_fx_chain()` on real stereo audio, verifying finite output, measurable wet processing, reverb tail extension, `wet=0` dry parity, and `< 500 ms` latency.
   - Tests `fx.add` / `fx.set` (`knob.*` + `cartridge_id` swap) + Undo/Redo via `CommandBus`.
   - Gesso `HeadlessSession` Mixer FX Rack test: adds a `wasm_fx` cartridge to a Mixer channel, tweaks dynamic knobs via UI buttons, captures golden PNG `/tmp/mixer_wasm_fx_rack.png`, and visually inspects it for zero overlap/clipping.
3. Full `pytest -q tests` + `tools/gate.py` 7/7 + `--self-test` green.
