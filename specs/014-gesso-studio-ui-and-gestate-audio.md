# Spec 014: Native Gesso Studio UI & Gestate Zero-GIL Audio Pipeline (`WRK-017`)

**Status:** Verified (shipped)

> **Status:** Active — Phase 0 (`~/gesso` `SPEC-020`), Phase 1 (`engine/live_audio.py`), & Phase 2 (`ui/gesso_app.py` `python3 -m ui --gesso` Topbar + Lens 1 + Lens 5) verified (`2026-12-21`); ready for Wayland dogfooding & Phase 3 (Lenses 2/3/4).
> **Depends on:**
> - Super Studio core & engine contracts: [specs/001-provenance-dag.md](001-provenance-dag.md), [specs/004-studio-ui-and-mixer-fx.md](004-studio-ui-and-mixer-fx.md), [specs/007-track-against-mixer.md](007-track-against-mixer.md), [specs/013-wasm-gesture-synth-cartridges.md](013-wasm-gesture-synth-cartridges.md)
> - Sibling Gesso Protocol v3 & `HeadlessSession`: `~/gesso/specs/020-interactive-app-surface-and-headless-session.md`
> - Sibling Gestate zero-GIL C audio host: `~/gestate/gestate/host.c` & `~/gestate/gestate/audiohost.py`

---

## 1. Problem & Motivation

Our current browser UI ([ui/static/app.js](file:///home/henri/super-studio/ui/static/app.js) — 4,619 lines of vanilla JS + `innerHTML` templating — plus [ui/server.py](file:///home/henri/super-studio/ui/server.py) — 1,390 lines of HTTP/JSON marshaling) has become the single largest source of friction and regressions in Super Studio:

1. **Recurring DOM/focus/rebuild bugs**: 5 of our 17 logged defects in [BUGS.md](../BUGS.md) (`BUG-003`, `BUG-004`, `BUG-012`, `BUG-013`, `BUG-017`) were caused by `innerHTML` rebuilds kicking focus out of text fields, dropping range-slider drags mid-autosave, browser drag-selection stealing piano-roll gestures, `e.preventDefault()` trapping `<select>` focus so `Space` opened menus, and silent JS state-key mismatches.
2. **Untestable UI layer**: Today `pytest` only tests HTTP API endpoints in `ui/server.py`; `app.js` only gets `node --check` syntax validation. Visual layout, pointer drags, focus transitions, and live playback glitches remain invisible until Henri hits them in a live songwriting session.
3. **Duplicated DSP between JS WebAudio and Python**: Live preview in `app.js` re-implemented Mixer routing, FX chains, and automation curves in browser WebAudio, causing divergence from offline Python DSP (`BUG-008`, `BUG-009`).

Replacing the HTML/WebAudio layer with **Gesso (Protocol v3 + `HeadlessSession`)** for GPU rendering/input and **Gestate's `host.c` C audio pipeline** for native zero-GIL real-time audio solves all three at once:
- **Direct in-process Python UI** over `core.ProvenanceGraph` and `engine.StudioRunner` (zero localhost HTTP server or JS state duplication).
- **100% display-free end-to-end headless testing** in `pytest`: simulated mouse clicks, note/fader drags, Finnish text typing, keystrokes, pixel/SVG readback via `gesso.HeadlessSession`, AND sample-exact PCM verification of live audio output via `host.c`'s `fill()` and `GESTATE_HOST_TAP`!
- **One single DSP truth**: live playback and offline `render_track_against_mixer` / `fx.apply` share `engine/mixer_dsp.py`, while `host.c` keeps Python and the GIL strictly out of the real-time audio thread.

---

## 2. Architectural Invariants & Boundaries

1. **Pure `core/` boundary untouched (`G06-core-boundary`)**: `core/` MUST NEVER import `ui/`, `gesso`, `engine/`, or native audio bindings.
2. **Zero Python in the real-time audio callback**: Following `gestate/host.c`'s rule, per-block audio mixing, audition synthesis, crossfading, metering, and ALSA/pipe output execute strictly in compiled C (`ctypes` releasing the GIL). Python only *prepares* PCM/control buffers off-thread and *publishes* them lock-free at block boundaries.
3. **Zero silent data loss**: Every musical edit (note, lyric, voice param, clip placement, curve point, fader, FX param) mutates canonical `ProvenanceGraph` nodes with immediate undoable history and debounced atomic `studio.json` persistence—never stored only in transient UI widgets.
4. **Single-process GPU guard (`T06`)**: Background neural renders (`FinnishSVSEngine`, `StemSynthEngine`, `AceStepEngine`, `GestureController`) run on a single serialized background worker queue so concurrent XPU renders can never collide, pushing status/progress/completion asynchronously to Gesso without freezing the UI or audio thread.
5. **Headless-first parity**: Every interactive lens and live audio transport path MUST have automated headless tests running with `WAYLAND_DISPLAY="" DISPLAY=""` and no physical sound card.

---

## 3. System Architecture

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    Super Studio Python Process                          │
│                                                                         │
│  ┌──────────────────────┐        ┌───────────────────────────────────┐  │
│  │  core/ (Pure Python) │◄──────►│ ui/controller.py                  │  │
│  │  ProvenanceGraph DAG │        │ (Canonical state, Undo/Redo,      │  │
│  │  Node/Derivation/Tag │        │  Autosave, Async Render Queue)    │  │
│  └──────────────────────┘        └──────────┬──────────────┬─────────┘  │
│                                             │              │            │
│                 ┌───────────────────────────┘              │            │
│                 ▼                                          ▼            │
│  ┌──────────────────────────────┐        ┌───────────────────────────┐  │
│  │ ui/gesso_app.py (5 Lenses)   │        │ engine/live_audio.py      │  │
│  │ gesso.Notebook (Protocol v3) │        │ + studio_audio_slots.c    │  │
│  │                              │        │ + gestate host.c ABI      │  │
│  │ • Topbar + Lens Tabs         │        │   (Zero-GIL C Audio Loop) │  │
│  │ • Lens 1: Piano Roll+Lyrics  │        │                           │  │
│  │ • Lens 2: Voices + FileDrop  │        │ • StemMixerSlot (live     │  │
│  │ • Lens 3: Tracks + Curves    │        │   gain/pan/mute/solo/auto │  │
│  │ • Lens 4: Mixer + FX Rack    │        │   + 40ms publish xfade)   │  │
│  │ • Lens 5: Provenance Graph   │        │ • AuditionSynthSlot (8-v  │  │
│  └──────────────┬───────────────┘        │   live piano-roll synth)  │  │
│                 │ NDJSON v3 (stdio)      │ • Peak/RMS/8-band meters  │  │
│                 │ + 30Hz patch_overlay   │ • ALSA / pw-play / tap    │  │
└─────────────────┼────────────────────────┴───────────────────────────┘  │
                  ▼                                                       │
┌──────────────────────────────────────┐                                  │
│  Gesso Runtime (Rust wgpu + drape)   │                                  │
│  • Interactive: gesso_watch --stdio  │  (or HeadlessSession in pytest)  │
└──────────────────────────────────────┘
```

---

## 4. Native Audio Pipeline (`engine/live_audio.py` + Gestate `host.c`)

### 4.1 Reusing `gestate/host.c`

Gestate's `gestate/host.c` (~746 lines, zero external dependencies beyond `clang` and optional `libasound2-dev`) already implements every hard real-time audio primitive Super Studio needs:
- Lock-free single-writer/single-reader `gestate_host_publish(h, render, mix, state)` with smooth complementary-ramp `fade_len` (40 ms) crossfade at block boundaries.
- Click-free master start/stop/quit fader (`gain` / `mute_len`) plus emergency `gestate_host_halt`.
- Transport state owned in C: `playing`, `advancing` / `held` (*"sounding while paused"* — ideal for auditioning Piano Roll notes when the song transport is stopped!), `position`, `clock`, `seek_to`, and `loop_start`/`loop_end`.
- Real-time diagnostics & metering: `dry` (underrun count), `worst_us` (max block render time vs. 5,333 µs @ 256 frames / 48 kHz), `peak()`, `rms()`, and 8-band real-time spectrum `band(0..7)`.
- Dual output backends: direct ALSA (`gestate_host_open` / `gestate_host_run_device`, ~30 ms latency) with automatic fallback to `pw-play` / `paplay` / `aplay` raw `float32` pipes (`gestate_host_run`), plus headless block rendering (`gestate_host_fill`) and pre-allocated output capture (`GESTATE_HOST_TAP` / `gestate_host_tap_read`).

**Source resolution strategy:** `engine/live_audio.py` locates `host.c` via `SUPER_STUDIO_GESTATE_DIR` → sibling `../gestate/gestate/host.c` → optional vendored fallback `engine/native/host.c`, and compiles `studio_audio.so` (`host.c` + `engine/native/studio_audio_slots.c`) once into a cached temp/build dir using `clang -O2 -shared -fPIC` (`-DGESTATE_ALSA -lasound` when `/usr/include/alsa/asoundlib.h` exists).

### 4.2 Super Studio C Render Slots (`engine/native/studio_audio_slots.c`)

Both slots conform strictly to `host.c`'s ABI:
- `int64_t t;` is the **first field** of every state struct (offset `0`), so `host.c`'s `seek_state()` and loop wrap work natively with zero extra glue.
- Both expose `render_block_f32(void *state, float *out, int64_t n, void *control)` and `render_block_mix_f32(void *state, float *out, int64_t n, void *control, double g0, double g1)`.

1. **`StemMixerSlot` (Live Track × Mixer + Phrase Playback):**
   - Holds `num_channels` (up to `32`) pre-rendered stereo `float32` channel buffers (rendered off-thread through our *exact* `engine/mixer_dsp.py` FX chains + clip `lead_in_sec`/`tail_sec` + Sends + pre-evaluated automation curves) plus an optional per-channel stereo peak readout array written per block for individual channel-strip VU meters!
   - Reads live per-channel overrides (`gain_linear`, `pan`, `muted`, `solo_mask`, `master_gain`) directly from `host.control` (smoothed with a 5 ms one-pole zipper-free ramp in C).
   - **Tactile mixing**: dragging a Mixer fader, pan, or mute/solo updates `host.control` atomically (`< 10 ms` ear response, zero rebuild!).
   - **Non-destructive structural edits**: moving a clip, editing an automation curve, or changing an FX parameter rebuilds the affected channel buffer on a background worker thread and calls `host.publish(new_slot)` — crossfading cleanly across 40 ms without clicks or transport stutter.

2. **`AuditionSynthSlot` (Instant Piano Roll Audition & Live Melody Preview):**
   - Lightweight 8-voice polyphonic 3-harmonic additive synth with 8 ms attack / 80 ms release envelopes (matching `PhraseSynthPlayer` in `app.js`, stereo `48 kHz`) plus a lock-free scheduled note-event list (for live `Space` melody playback in Lens 1) AND a lock-free ring of immediate audition impulses in `host.control` (for instant pitch feedback when clicking/dragging a note on the Piano Roll while `advancing = 0`).
   - Can run either standalone (Lens 1 Composer) or mixed simultaneously alongside `StemMixerSlot` inside a tiny composite `StudioAudioState` root slot so auditioning a note never requires stopping or swapping the host!
   - **Future synergy (`WRK-014` & Gestate):** Because `host.c` accepts any `(render_fn, mix_fn, state)` triple, compiled `gestate` `.so` synths and future native/WASM synth cartridges can plug directly into the exact same `Host`!

### 4.3 Live Metering & Playhead Loop (30 Hz)

When `host.playing` is true (or during active audition decay), a lightweight timer thread in `ui/gesso_app.py` polls at `30 Hz`:
- `pos_sec = host.position / 48000.0` → converts to `beat = pos_sec * bpm / 60.0`
- `master_peak = host.peak()`, `master_rms = host.rms()`, `bands = [host.band(k) for k in range(8)]`, and per-channel peaks from `StemMixerSlot`
- Pushes **only** `app.patch_overlay("live_transport", [...])` (playhead vertical line in Piano Roll / Tracks + Master/Channel meter bars in Mixer) — zero full-scene JSON serialization, zero `drape-core` re-solve, and `0%` idle CPU when stopped (`idle_fps = 0`).

---

## 5. Studio UI Layout & Lens Contracts (`ui/gesso_app.py`)

### 5.1 Shared Persistent Topbar (`screen_commands` + pinned widgets)

Always pinned at `[0, 0, viewport_w, 44]` across all 5 lenses (`shell_policy.show_hud = false`, `escape_exits = false`, `default_hotkeys = false`):
- Brand + live autosave badge (`Saved` / `Saving…` / `Error`)
- `SegmentedTabs`: `1 · Composer`, `2 · Voices`, `3 · Tracks`, `4 · Mixer`, `5 · Graph`
- `#bpm` numeric control (`30..260`, guarded cleanly matching `BUG-005`) + `#key` readout badge
- Transport buttons: `▶ Play (Space)` / `■ Stop` + live `MM:SS / Bar:Beat` clock
- `↶ Undo` (`Ctrl+Z`) / `↷ Redo` (`Ctrl+Shift+Z`)
- Background render pill (`Idle` / `Rendering SVS… 1.4s` / error toast)

### 5.2 Five Focused Lenses

| Lens | `shell_policy` | Primary Surfaces (`screen_commands` + `hit_regions` + v3 widgets) |
|---|---|---|
| **1 · Composer & Lyrics** | `camera_pan=False`, `camera_zoom=False`, `show_minimap=False` | Subbar (`Phrase` `Dropdown`, inline rename `TextInput`, `+ Phrase`, `Delete`, `Detect Key → #key`, `Voice` `Dropdown`, `Seed` + `🎲`, `⚡ Preview Guide`, `✦ Render`). **Piano Roll** (`C2..E6`, `in_key` row tinting, `Bars`/`Snap`/`Zoom`, `hit_regions` for click-add, body-drag move, right-edge `ew-resize`, right-click delete, `Shift`/marquee multi-select for `WRK-015`, instant audition). Right dock: **Finnish Lyrics** multi-line `TextArea` (`TextEditBuffer` with Finnish IME + Undo + Copy/Paste), live syllable/note guard chips & IPA G2P. Bottom collapsible **Phrase Renders** drawer + per-take Seed/🏷. |
| **2 · Instruments & Voices** | `camera_pan=False`, `camera_zoom=False`, `show_minimap=False` | Left `ScrollArea` list of voices (`+ Instrument`, `+ Vocal`). Right inspector: name, role, engine `Dropdown` (`finnish_svs`, `stem_synth`, `wasm_synth`, `acestep`, `guide_synth`), Studio Singer / reference WAV `Dropdown` + **`+ Upload WAV/FLAC` native file dialog & `file_drop` zone**, caption `TextArea`, LoRA/model params, and `WRK-014` dynamic cartridge knobs. |
| **3 · Tracks & Arrangement** | `camera_pan=False`, `camera_zoom=False`, `show_minimap=False` | Left `ScrollArea` palette (Rendered Clips + Nested Tracks + `+ Automation Curve` form with strict `OverlappingAutomationError` feedback). Main **Multi-Lane Timeline** (`hit_regions` for drag-reposition clip beat/lane, clip inspect `→ channel`, waveform sparklines, editable `curve` SVG/vector polylines, live `patch_overlay` playhead) + `✦ Render Track × Mixer` & `Bounce Dry`. |
| **4 · Mixer & FX** | `camera_pan=False`, `camera_zoom=False`, `show_minimap=False` | Topbar (`MixBoard` `Dropdown`, `+ MixBoard`, `+ Channel`, `Track` `Dropdown`, `✦ Render Track × Mixer`, unmapped-channel `+ Add Strip` banner). Horizontally scrollable **Channel Strips** (`channel_key`, vertical fader `hit_region` with `ns-resize` + live `host.control` writes, pan slider, M/S toggles, live Peak/RMS/8-band meter overlay, dynamic `+ Send` slots). Bottom horizontal **FX Rack** (`+ Add FX`, Presets, Sidechain picker, per-module knobs, `✦ Render FX → Clip`). |
| **5 · Provenance Graph** | `camera_pan=True`, `camera_zoom=True`, `show_minimap=True` | Native Gesso `SpatialWorkspace` + `drape-core` semantic-zoom cards (`Macro`/`Meso`/`Micro`), directed Bezier dependency edges, interactive `OutputPort → InputPort` edge authoring, `Show hidden (N)` toggle, `Refresh Active Stale (N)`, `Prune Unused (N)`, `Ctrl+K` node search, and right-side **Node Inspector** (`Thaw`, `Detach`, `Fork`, `Bind Tag`, hashes, metrics). |

### 5.3 Cross-Lens Selection & Focus Rules

- `StudioController.selected_entity_id` persists across lens switches (preserving `DEC-015`).
- Clicking any non-text canvas/region explicitly blurs active `TextInput`/`TextArea`, guaranteeing `Space` always triggers live audio playback when editing Piano Roll or Tracks (`BUG-013` permanently impossible).
- Dragging any Piano Roll note, Timeline clip, or Mixer fader holds Gesso's `capture_drag` lock until `pointer_up`; background debounced autosave or 30 Hz meter `patch_overlay` updates NEVER disrupt drag or focus (`BUG-003`, `BUG-012` permanently impossible).

---

## 6. Phased Rollout Plan (Incremental, Zero Big-Bang Risk)

Existing `ui/server.py` + `ui/static/` stay working untouched until Phase 4 parity is ear- and eye-verified:

- **Phase 0 (in `~/gesso`):** Implement `~/gesso/specs/020-interactive-app-surface-and-headless-session.md` (`Protocol v3` + `HeadlessSession`) and verify all 5 SPEC-020 worked examples + `gesso/tools/gate.py`.
- **Phase 1 (Native Audio Engine):** Implement `engine/native/studio_audio_slots.c` + `engine/live_audio.py` on top of `gestate/host.c`, with `tests/test_live_audio.py` verifying zero-click `fill()`/`tap()`, automation fade RMS, live fader `control` response, and 8-voice audition synth offline.
- **Phase 2 (Vertical Slice — Launchable via `python3 -m ui --gesso`):** Extract `ui/controller.py` (shared pure-Python state/commands from `ui/server.py`), build `ui/gesso_app.py` with **Topbar + Lens 1 (Composer Piano Roll + Lyrics) + Lens 5 (Provenance Graph)**, wire live `AuditionSynthSlot` + background render worker, and add `tests/test_gesso_studio_headless.py` driving `gesso.HeadlessSession` end-to-end.
- **Phase 3 (Full 5-Lens Parity):** Add **Lens 2 (Voices + `file_drop`)**, **Lens 3 (Tracks & Automation)**, and **Lens 4 (Mixer + FX Rack + live 30 Hz meters)** with full `HeadlessSession` + audio-tap tests and real Wayland songwriting dogfooding.
- **Phase 4 (Cutover):** Make `--gesso` the default for `python3 -m ui` (retaining `--web` temporarily if desired, then deleting the 4,619-line `ui/static/` HTML UI once Henri confirms daily-driver parity).

---

## 7. Worked Examples (POS & NEG — Mandatory Automated Verification)

### Example 1 (POS): Headless Composer Session — Note Drag, Finnish Lyrics, `Space` Playback & Audio Tap
- Open a temp project in `gesso.HeadlessSession(studio_app, 1280, 720, software=True)` + headless `LiveAudioEngine(tap_frames=48000)`.
- **Piano Roll edit**: Click Piano Roll at `(beat=0.0, pitch=A3)` to add a note, drag its right edge (`ew-resize`) by `+1.0 beat` while a debounced autosave fires mid-drag -> verify note duration increased by exactly `1.0 beat`, drag never dropped (`BUG-004`/`BUG-012` guard), and `AuditionSynthSlot` emitted non-silent pitch-accurate PCM on the tap.
- **Finnish Lyrics**: Click the multi-line Lyrics `TextArea`, type `"Tähti kuusen latvassa"`, press `Space` -> inserts a space into lyrics (does NOT start transport), live syllable count & IPA G2P update immediately, and `studio.json` persists the exact UTF-8 string.
- **Focus blur + Transport**: Click Piano Roll, press `Space` -> blurs lyrics, starts live `AuditionSynthSlot` melody playback (`host.playing == True`), advances `patch_overlay("live_transport")` playhead X position across ticks, and `HeadlessSession.render_png()` renders distinct note, lyrics, and cyan playhead pixels on Mesa `llvmpipe`.

### Example 2 (POS): Headless Track × Mixer Live Playback, Automation Fade & Live Fader Drag
- Build a 2-channel Track (`piano`, `vocal`) with a `Fade Out (0 → -18 dB)` automation curve on `piano` and render into `StemMixerSlot`.
- Step `host.fill()` across the 4-beat curve and verify measured RMS drops monotonically (`rms_start > rms_end * 4.0`, `BUG-009` parity with offline `render_track_against_mixer`) with max inter-sample delta `< 0.15` (zero click/pop across `publish` crossfade).
- In `HeadlessSession` on Lens 4 (Mixer), drag the `piano` vertical fader down to `-12 dB` while `30 Hz` meter patches arrive -> drag stays captured (`BUG-012` guard), `host.control` updates immediately, and subsequent `host.fill()` RMS drops by `~12 dB` without re-rendering the channel buffer.

### Example 3 (POS): Headless Provenance Graph (`Lens 5`) Zoom, Selection & Active Stale Refresh
- Switch via `SegmentedTabs` to `5 · Graph`: verify `shell_policy` flips `camera_pan=True, camera_zoom=True, show_minimap=True`.
- Verify `selected_entity_id` from Lens 1 stays selected (`DEC-015`).
- Click `Thaw` on a derived phrase in the Node Inspector -> new mutable phrase appears in `ProvenanceGraph` and in `SpatialWorkspace.cards`.
- Render PNG at `Macro (0.4x)` and `Micro (1.4x)` in `HeadlessSession` and verify non-empty card and Bezier wire pixels.

### Example 4 (NEG): Guardrails — Invalid BPM, Overlapping Automation, Render Error & Missing Audio Device
- Set `#bpm` to `10` -> rejected (`[30..260]` invariant, `BUG-005`), toast displayed, graph unchanged.
- Attempt to add overlapping `gain_db` automation curve on `piano` beats `[0..4]` and `[2..6]` -> `OverlappingAutomationError` surfaced cleanly in UI toast/banner without corrupting `studio.json`.
- Inject an exception inside the background GPU render worker -> UI remains responsive, error banner displays message cleanly, and subsequent edits/renders succeed.
- Initialize `LiveAudioEngine` on a machine/CI container with no ALSA device and no `pw-play`/`paplay`/`aplay` -> falls back cleanly to headless/silent mock sink with an explicit status indicator instead of crashing the UI.

---

## 8. Blind Spots

- **Real audio listening & acoustics**: `host.fill()` and `GESTATE_HOST_TAP` verify sample-level continuity, pitch, RMS slopes, and zero pops before the sound card, but cannot evaluate musical feel, vocal timbre, stereo depth, or room/headphone acoustics—human ear-checks remain mandatory (`CHARTER.md`).
- **Real-time Linux audio hardware jitter**: Offline `fill()` tests cannot catch ALSA/PipeWire buffer underruns caused by competing desktop workloads or GPU driver stalls; live monitoring of `host.dry` and `host.worst_us` during real Wayland sessions is required.
- **Wayland ergonomics & visual craft**: `HeadlessSession` pixel checks catch overlap, clipping, and dead controls, but cannot judge visual balance, font legibility at real monitor viewing distance, or piano-roll mouse feel; real songwriting dogfooding remains the final gate before retiring `ui/static/`.
