# SPEC-069 — Microtonal Tuning Support (`.scl` Scala Files & Just Intonation for WASM Synths)

> Status: **Active** (`WRK-074`)
> Seam: `core/tuning.py`, `engine/wasm_cartridge.py`, `engine/wasm_synth_engine.py`, `engine/wasm_audition.py`, `engine/live_audio.py`, `engine/guide_synth.py`, `engine/runner.py`, `engine/runner_mix.py`, `engine/bundle.py`, `ui/cmd/tuning.py`, `ui/gesso/editors_extra.py`, `ui/gesso/handlers_editors.py`

## 1. Problem & Goal

Piano Roll audition, live MIDI playback, and all 25 Gestate WASM synths currently hardcode 12-TET (`440.0 * 2**((p - 69) / 12)`), preventing composers from using pure *Just Intonation* (`5/4` beatless major thirds), *Bohlen-Pierce* (`3/1` tritave scales), *19-EDO* / *24-EDO* quarter-tones, historical temperaments, or arbitrary `.scl` Scala tuning files.

`SPEC-069` adds exact microtonal tuning across all 25 WASM synths (both monophonic `derived.f0_hz` and polyphonic `voice_bank` cartridges), Guide Synth, and live MIDI audition with zero `v1` golden-fixture hash drift and full `project.bundle` portability.

## 2. Pure-Stdlib Scala `.scl` Parser & Tuning Table (`core/tuning.py`, `G06` Clean)

### 2.1 Scala `.scl` Format Support
- `parse_scl_text(text: str, *, name: str = "") -> ScalaScale`:
  - Ignores `!` comment lines; reads description line, integer note count `N` (`1..128`), and `N` pitch entries (cents containing `.` or positive integer/rational ratios `p/q` or `p`, with inline comments after whitespace ignored).
  - Implicit degree `0` is `1/1` (`0.0` cents); degree `N` is the repeating period (e.g., `2/1` octave or `3/1` Bohlen-Pierce tritave).
  - Fails closed (`ValueError`) on invalid counts, zero/negative ratios, non-positive periods, or non-finite cents.
- Built-in presets (`BUILTIN_TUNINGS`): `12tet`, `just_5limit`, `pythagorean`, `meantone_qc`, `harmonic7`, `edo19`, `edo24`, `edo31`, `bohlen_pierce`, `slendro5`, `pelog7`.

### 2.2 Canonical Tuning Spec (Zero `v1` Hash Drift)
- Optional canonical tuning dict stored in `voice.payload["default_params"]["tuning"]` (per-voice override) OR project-level `value` node (`#tuning`, `type="json"` / `param_name="tuning"`):
  ```json
  {
    "preset": "just_5limit",
    "root_midi": 60,
    "a4_hz": 440.0,
    "name": "5-Limit Just Intonation",
    "scl_text": "... (only when preset == 'custom') ...",
    "scl_path": "assets/tunings/custom.scl (optional)"
  }
  ```
- **Omitted completely when standard 12-TET (`preset == "12tet"` and `a4_hz == 440.0`)** so existing `v1` projects and golden fixtures retain bit-identical `content_hash`.
- Precedence: `voice.default_params["tuning"]` overrides project `#tuning`; drum-kit cartridges (`cart.drum_map`) bypass microtonal pitch remapping automatically so GM kit pieces stay intact.

### 2.3 Exact Frequency & `voice_bank` Mapping
- `TuningTable.midi_to_hz(midi: float) -> float`: maps integer MIDI keys via exact period/degree ratios around `root_midi` (`root_hz = a4_hz * 2**((root_midi - 69)/12)`), and fractional MIDI smoothly via log-linear cents interpolation.
- `TuningTable.nearest_12tet_and_ratio(midi: int) -> tuple[int, float, float]`: returns `(nearest_midi_0_127, ratio = f_tuned / f_12tet, residual_cents)`.

## 3. Universal WASM Synth & Live Audio Execution

- **Monophonic WASM cartridges (`derived.f0_hz` — Violin, Erhu, Theremin, Tuba, Windpipe, Bottleneck, Stepper):**
  - `bind_gesture_slots(..., tuning=tuning)` computes `f0_100hz = tuning.midi_to_hz(nom_midi) * 2**(pitch_dev / 1200)` directly — native exact Hz with zero resampling.
- **Polyphonic `voice_bank` WASM cartridges (`Int` MIDI slot — Choir, Rhodes, Acid 303, Marimba, Bells, Pads, Polysaw, Moog Sub, etc.):**
  - Groups notes by `round(residual_cents, 1)` into detune buckets. For each non-zero bucket (`|residual_cents| >= 0.25`), remaps notes to `nearest_midi`, time-scales `(start_sec, end_sec, total_dur, knob_curves)` by `ratio = f_tuned / f_12tet`, renders through the WASM worker, and resamples back by `1 / ratio` with Catmull-Rom cubic interpolation to exact `total_frames`.
  - Guarantees **`< 0.5` cent frequency accuracy**, **sample-exact onset/offset timing**, and **zero FFT phase-vocoder smearing** across every polyphonic WASM cartridge without recompiling `.wasm` binaries.
- **Live MIDI Audition & Guide Synth:**
  - `WasmLiveAuditionCache` includes `tuning_sig` in cache keys and renders exact microtonal single-note previews (native for monophonic, Catmull-Rom `ratio` resample for `voice_bank`).
  - `LiveAudioEngine.set_tuning(tuning)` and `render_notes_to_guide(..., tuning=tuning)` honor exact `tuning.midi_to_hz(p)`.
- **Portable Bundles (`engine/bundle.py`):**
  - Audits & bundles any external `scl_path` into `project/assets/tunings/<sha12>_<name>.scl` (in addition to inline `scl_text`).

## 4. CommandBus Verbs & Gesso UI

- `tuning.set <voice_id|project> preset=<id> [root=<midi|C4>] [a4=<hz>]`
- `tuning.load <voice_id|project> path=<file.scl> [root=<midi|C4>] [a4=<hz>]`
- `tuning.clear <voice_id|project>`
- `tuning.info [voice_id|project]`
- **Gesso Voice Editor (`ui/gesso/editors_extra.py`):** Compact **Tuning** control strip (Preset dropdown, Root note selector, `A4` pitch cycle `440/432/415 Hz`, and live cent-deviation summary) + `.scl` drag-and-drop import.

## 5. Worked Examples (`POS` / `NEG`)

### `POS-01`: Pure 5-Limit Just Intonation Exact Frequency Accuracy (`5/4` Major Third & `3/2` Fifth)
- Tuning `gestate_theremin_v1` (monophonic `derived.f0_hz`) AND `gestate_epiano_v1` / `gestate_choir_v1` (polyphonic `voice_bank`) to `just_5limit` rooted at `C4` (`60`):
  - MIDI `60` (`C4`) renders within `±1.5` cents of `261.6256 Hz`.
  - MIDI `64` (`E4`) renders within `±1.5` cents of `261.6256 * 5/4 = 327.032 Hz` (**~13.7 cents flatter** than 12-TET `329.628 Hz`!).
  - MIDI `67` (`G4`) renders within `±1.5` cents of `261.6256 * 3/2 = 392.438 Hz`.
  - A C-major triad `[60, 64, 67]` rendered on `gestate_epiano_v1` / `gestate_stereopad_v1` sounds beatless and pure vs 12-TET.

### `POS-02`: Custom `.scl` Scala File Import (Bohlen-Pierce & 19-EDO) + Portable Bundle
- `tuning.load <vid> path=custom_bp.scl root=C4` parses a 13-step `3/1` Bohlen-Pierce `.scl` file:
  - MIDI `60 + 13 = 73` maps to exact tritave `3.0 * f(60)` (`784.88 Hz`, NOT `2.0 * f(60)`!).
  - `project.bundle` copies the `.scl` asset into `assets/tunings/` and passes self-contained portability audit.
  - Project-level `#tuning` applies to voices without overrides and marks takes `STALE` on change.

### `POS-03`: Zero `v1` Golden-Fixture Drift, Drum-Kit Immunity & Gesso Voice Editor UI
- Clearing tuning (`tuning.clear` or `preset=12tet a4=440`) removes the optional `tuning` key completely (`content_hash` matches original `v1` hash).
- Drum-kit cartridge (`gestate_drums_v1`) ignores microtonal pitch remapping so MIDI 36/38/42 still trigger Kick/Snare/Hat.
- Headless Gesso Voice Editor renders the Tuning controls cleanly with zero overlaps or tofu boxes.

### `NEG-01`: Fail-Closed Validation on Malformed `.scl` & Bad Parameters
- Malformed `.scl` (zero denominator `5/0`, negative ratio `-3/2`, mismatched note count, empty/zero notes, non-positive period) raises `ValueError` and fails `tuning.load` cleanly without mutating the graph.
- Unknown `preset`, out-of-range `root` (`-1`, `128`), or out-of-range `a4` (`50`, `2000`) fail closed cleanly.
