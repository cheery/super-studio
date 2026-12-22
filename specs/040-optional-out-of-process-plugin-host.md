# SPEC-040 — Optional Out-of-Process CLAP / LV2 / VST3 Plugin Worker Bridge (`WRK-048`)

> **Status:** Architectural Blueprint / Optional Future Plan (not scheduled for immediate build).
> **Purpose:** Define *how* external audio plugins (CLAP, LV2, VST3/VSTi) can be supported cleanly **if ever built**, without putting a "VST-shaped dent" into Super Studio's provenance-first architecture, Gesso GPU UI, or zero-GIL Gestate C audio engine.

## 1. Non-Negotiable Isolation & Beauty Invariants

If plugin hosting is ever implemented, it MUST preserve all five invariants:

1. **Zero In-Process Plugin Loading:** Super Studio's Python/Gesso/Gestate processes MUST NEVER `dlopen()` any `.clap`, `.vst3`, or `.so` plugin binary. Every plugin runs inside an isolated, optional external subprocess (`super-studio-plugin-host`) speaking NDJSON over `stdin`/`stdout` (matching `engine/wasm_worker.mjs`, `engine/stem_worker.py`, and `engine/svs_worker.py`).
2. **Zero Real-Time Audio-Thread Coupling & Zero PDC Complexity:** Live playback stays 100% inside Gestate's zero-GIL C `host.c` playing pre-rendered 48 kHz stereo WAV stems. The plugin worker renders offline (deterministic block-by-block), queries the plugin's reported `latency_samples`, trims leading latency automatically, and measures natural `tail_sec` decay — eliminating live XRUNs and Plugin Delay Compensation (PDC) graphs entirely.
3. **Zero Foreign GUI Embedding in Gesso:** Native X11/Wayland/Win32 plugin windows are NEVER embedded into Gesso's GPU window. All plugin parameters render natively as clean Gesso controls (identical to WASM cartridges). An optional `"Open Native UI"` action spawns the plugin's native editor in the worker's own separate OS window and syncs updated parameters + state hash back on apply/close.
4. **Provenance-First & Readable `studio.json`:** Explicit numeric parameters live in canonical `params: {id: value}` dicts inside `voice` / `fx_chain` nodes. If a complex synth requires an opaque binary state chunk (e.g. wavetable/sampler patch), that chunk is stored as a content-addressed blob in `audio/`/`blobs/` and referenced only by `state_sha256` — keeping `studio.json` clean, diffable, and hash-verifiable.
5. **Zero-Dependency Core & Portable Playback:** Super Studio builds, starts, and runs identically when no plugin host binary is installed. Opening a project on a machine *without* a referenced VST3/CLAP plugin still plays all cached `realization` WAV stems cleanly and marks the missing plugin explicitly instead of crashing.

## 2. Format Strategy (One Protocol, Three Formats)

| Priority | Format | Why | Notes |
| --- | --- | --- | --- |
| **1 (Primary)** | **CLAP** (`.clap`) | Clean MIT C-ABI, zero proprietary SDK licensing, native polyphonic per-note modulation (maps 1:1 to `SPEC-026` Note Shells: `slide`, `vibrato`, `tremolo`, `swell`) | Ideal first backend for `super-studio-plugin-host` (Rust via `clack-host` or tiny C++17) |
| **2** | **LV2** (`.lv2`) | Standard open Linux audio ecosystem (`lilv` / `suil`), huge catalog of free studio effects & synths | Implemented as a second backend inside the same worker binary |
| **3** | **VST3 / VSTi** (`.vst3`) | Broadest commercial & cross-platform compatibility requested by external collaborators | Same worker protocol (via VST3 SDK or `clap-wrapper` bridge); strictly isolated out-of-process |

> Legacy VST2 (`.so`/`.dll`) is intentionally out of scope due to deprecated licensing and ABI fragility.

## 3. Canonical DAG Integration (No New Node Kinds Needed)

External plugins fit into Super Studio's **existing** canonical node kinds with zero schema disruption:

### 3.1 Instrument Plugins (`VSTi` / `CLAPi` / `LV2i`) → `voice` Node
- `engine_id = "plugin_synth"`
- `model_ref = "<format>:<plugin_uid>"` (e.g. `"clap:com.u-he.diva"`, `"vst3:565354..."`, `"lv2:http://..."`)
- `default_params`:
  ```json
  {
    "plugin_format": "clap",
    "plugin_uid": "com.example.synth",
    "plugin_name": "Example Synth",
    "params": {"cutoff": 0.62, "resonance": 0.25},
    "state_sha256": "<optional 64-hex content-addressed preset blob>",
    "tail_sec": 2.0
  }
  ```
- Rendered by `PluginSynthEngine` (`engine/plugin_engine.py`, implementing `AudioEngine` protocol) → produces immutable content-addressed `realization` WAV with exact `lead_in_sec`, `core_duration_sec`, `tail_sec`, and `STALE` invalidation whenever notes, BPM, `params`, or `state_sha256` change.

### 3.2 Effect Plugins (`VST3` / `CLAP` / `LV2` FX) → `fx_chain` Module
- Additive module type `type = "plugin_fx"` inside `fx_chain.payload["modules"]` (mirroring `type = "wasm_fx"` in `SPEC-033`):
  ```json
  {
    "type": "plugin_fx",
    "enabled": true,
    "plugin_format": "clap",
    "plugin_uid": "org.airwindows.toTape",
    "plugin_name": "ToTape",
    "params": {"input": 0.5, "soften": 0.35},
    "state_sha256": ""
  }
  ```
- Executed inside `engine/mixer_dsp.py::process_fx_chain()` via the warm `PluginHostWorkerPool` (exact same pattern as `engine/wasm_fx.py`), with pre-computed latency trim and tail preservation so offline bounces and live Mixer previews remain 1:1.

## 4. Worker Wire Protocol (`super-studio-plugin-worker/v1`)

External binary discovery order:
1. `SUPER_STUDIO_PLUGIN_HOST` env var
2. `<repo>/bin/super-studio-plugin-host` or `PATH` (`super-studio-plugin-host`)

Stateless/warm JSON-lines requests over `stdin` → `stdout`:

| Command | Request Fields | Response Fields |
| --- | --- | --- |
| `discover` | `{"cmd":"discover","paths":[...]}` | `{"ok":true,"plugins":[{"format","uid","name","vendor","is_instrument","is_fx","param_count"}]}` |
| `inspect` | `{"cmd":"inspect","format","uid"}` | `{"ok":true,"params":[{"id","name","min","max","default","unit","is_stepped"}],"has_gui":bool}` |
| `render_synth` | `{"cmd":"render_synth","format","uid","sample_rate":48000,"bpm":120.0,"notes":[...],"params":{...},"state_path":null,"core_duration_sec":8.0,"max_tail_sec":4.0,"output_wav":"/tmp/..."}` | `{"ok":true,"output_wav":"...","latency_samples":128,"actual_tail_sec":1.42,"duration_sec":9.42}` |
| `render_fx` | `{"cmd":"render_fx","format","uid","sample_rate":48000,"input_wav":"...","output_wav":"...","params":{...},"state_path":null,"max_tail_sec":4.0}` | `{"ok":true,"output_wav":"...","latency_samples":64,"added_tail_sec":1.15}` |
| `edit_ui` | `{"cmd":"edit_ui","format","uid","params":{...},"state_path":null,"out_state_path":"/tmp/..."}` | `{"ok":true,"params":{...},"state_path":"...","changed":true}` (opens separate native window, returns updated params + state on Apply/Close) |

### Safety & Determinism Guards
- **Watchdog timeout:** Every `render_synth` / `render_fx` job enforces a wall-clock timeout (e.g. `30 s`); hung plugins are `SIGKILL`ed and the pool respawns cleanly.
- **Crash isolation:** Non-zero exit / `SIGSEGV` in a plugin returns a structured `PluginWorkerError` toast without touching the main app or audio thread.
- **Latency & NaN/Inf sanitization:** Worker trims exact `latency_samples` from the start of the output buffer, clamps non-finite samples to `0.0`, and appends a 10 ms de-click tail fade-out.
- **Optional Future Live-MIDI Audition Mode:** If low-latency MIDI keyboard playing through a `VSTi`/`CLAPi` is later desired (`WRK-029`), add a dedicated optional `"audition_stream"` mode inside the **same isolated worker** (streaming PCM over a local pipe/ring into Gestate or directly to ALSA/PipeWire), never in-process.

## 5. UI Integration (`ui/gesso_app.py`)

- **Zero clutter when absent:** If `super-studio-plugin-host` is not installed, no plugin clutter appears in the UI (or a single subtle Settings note).
- **Unified Voice & FX Rack UX when installed:**
  - Voice Editor engine dropdown gains `Plugin (CLAP/LV2/VST3)` with a searchable plugin picker and pinned Gesso parameter sliders (top 8–12 parameters + searchable parameter drawer) plus an optional `↗ Native UI` button.
  - Bottom Horizontal FX Rack `+ FX` menu gains `Plugin FX` cards with purple/teal accent matching WASM FX cards, inline draggable `fx_bar` sliders, and optional `↗ Native UI`.
  - CommandBus verbs: `plugin.scan`, `plugin.set_param <node_id> ...`, `plugin.open_ui <node_id>`.

## 6. Worked Examples

### POS-1: Offline CLAP Synth Render With Latency Compensation & Cache Hit
1. User creates `voice` `"Warm Analog Pad"` (`engine_id="plugin_synth"`, `model_ref="clap:org.surge-synthesizer.surge-xt"`, `params={"cutoff": 0.45}`).
2. Renders a 4-bar phrase (`core_duration_sec=8.0`): worker processes MIDI notes + `Note Shell` pitch-bend/mod expressions offline, trims `latency_samples=64`, captures `1.6 s` release tail, writes 48 kHz stereo WAV, and stores it as an immutable `realization` node.
3. Re-rendering with unchanged recipe hits the content-addressed cache in `< 2 ms` without spawning the plugin.

### POS-2: Optional Native Plugin UI Sync Back to Canonical Provenance
1. User clicks `↗ Native UI` on `fx_chain` module `"CLAP Reverb"`.
2. Worker opens the plugin's native window in its own OS process; user tweaks `Decay` and `Damping` and clicks **Apply / Close**.
3. Worker returns updated `params` + new `state_sha256` blob → Super Studio commits one clean Undo step to `fx_chain`, marks downstream bounces `STALE`, and hot-swaps live Mixer audio cleanly.

### POS-3: Opening a Plugin Project on a Machine Without That Plugin
1. Friend sends a project containing a commercial VST3 synth take to Henri's Linux machine (which does not have that VST3 installed).
2. Super Studio opens `studio.json` cleanly, plays the cached `realization` WAV stem in Tracks & Mixer with zero errors, and displays `⚠ Plugin unavailable locally (playing cached take)` on the Voice node instead of failing to load.

### NEG-1: Buggy VST3 Segfaults Mid-Render
1. A third-party VST3 crashes with `SIGSEGV` during `render_fx`.
2. Only the isolated `super-studio-plugin-host` worker exits; Super Studio catches exit code `-11`, surfaces a clean toast `"Plugin crashed (isolated worker restarted): <Plugin Name>"`, keeps live playback uninterrupted, and leaves `studio.json` untouched.
