# SPEC-061 — Choir Instruments: `gestate_choir_v1` Polyphonic Formant Choir & Finnish SVS Multi-Singer Choir Ensemble (`WRK-068`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-068`
- **Owner:** WASM Library (`models/wasm/gestate_choir_v1/`) + SVS Engine (`engine/svs_engine.py`) + Voice UI (`ui/cmd/phrase_voice_score.py`, `ui/gesso/{editors_extra,handlers_editors}.py`)

## Problem

Super Studio ships solo vocals (`finnish_svs_v2`) and 24 instrumental WASM cartridges, yet lacks choir voices — both an instant polyphonic playable vowel-morphing choir (`Mmm → Ooh → Oh → Aah → Eeh`) and a multi-singer choir ensemble mode for singing real Finnish lyrics with rich stereo depth.

## Contract & Invariants

1. **Part A — `gestate_choir_v1` Polyphonic Stereo Formant Choir WASM Cartridge**:
   - Compiled from `models/wasm/gestate_choir_v1/source.ges` using `tools/export_gestate_cartridge.py --zip`, passing Super Studio's strict `load_cartridge()` validation (`ALLOWED_WASM_IMPORTS`, `voice_bank`, 6-voice polyphony, 48 kHz true stereo).
   - Exposes 6 musical knobs (`vowel`, `tract`, `ensemble`, `breath`, `vibrato`, `hall`) where `vowel` (`0..1`) smoothly morphs across `Mmm → Ooh → Oh → Aah → Eeh` formants (directly controllable via Mod Wheel CC1 & phrase/track automation) and `tract` scales vocal-tract length (`Bass/Male ↔ Mixed SATB ↔ Soprano`).
   - Ships 5 curated presets (`cathedral_aah`, `monastery_ooh`, `hushed_mmm`, `angelic_soprano`, `dark_cinema_choir`), full taxonomy metadata (`family="pads"`, `tags`, `description`, `playing_tips`), and shareable `.sswasm.zip` archive.
   - Zero non-finite samples, zero hard clipping (`peak <= 0.96`), and silent idle (`RMS < 1e-5` on empty note render).
2. **Part B — Finnish SVS Multi-Singer Choir Ensemble (`finnish_svs` Voice params)**:
   - Optional parameters on `voice.payload["default_params"]`:
     - `choir_voices: int` (`1..6`, default `1` = solo; omitted when `1` for zero `v1` hash drift).
     - `choir_section: str` (`"mixed"` | `"female"` | `"male"` | `"same"`, default `"mixed"`).
     - `choir_spread: float` (`0.0..1.0`, default `0.65`).
   - Pure deterministic planner `plan_choir_singers()` in `engine/svs_engine.py` assigns per-singer reference audio paths from `models/voices/` (or the voice's own reference when `"same"`), distinct deterministic seeds, stereo stage panning across `[-spread, +spread]`, zero-mean pitch micro-drift (`±5..10 cents`), natural per-note onset micro-timing jitter (`±10..24 ms`), and slightly staggered vibrato rates (`5.0..6.1 Hz`) so layered singers sound like a real human ensemble rather than phase-locked flanging.
   - Executes singers sequentially on the single warm persistent `svs_worker.py` (strictly respecting Trap `T05` single-XPU memory limits), blending stereo output with `1 / sqrt(N)` energy normalization and smooth peak protection.
   - When `choir_voices == 1` (default), `FinnishSVSEngine.render()` follows the exact single-singer path with zero overhead.
3. **CommandBus & Voice Editor UI**:
   - `voice.update <voice_id> [choir_voices=1..6] [choir_section=mixed|female|male|same] [choir_spread=0..1]` validates bounds fail-closed and commits atomically with Undo/Redo.
   - Voice Editor (`ui/gesso/editors_extra.py`) displays a compact **Choir Ensemble** card on the right panel whenever `engine_id == "finnish_svs"`, with zero overlap at compact `1219×686` viewports and zero missing-glyph tofu boxes (`T02`).

## Worked Examples

### POS-01: `gestate_choir_v1` Renders Polyphonic SATB Chords & `Mmm → Aah` Vowel Morph
- **Given** a 4-note SATB chord phrase rendered via `WasmSynthEngine` with `model_ref="gestate_choir_v1"`.
- **When** rendered at `vowel=0.0` (`Mmm`), `vowel=0.75` (`Aah`), and with a `knob.vowel` automation sweep `0.0 → 1.0`.
- **Then** all renders produce true stereo 48 kHz audio with `wasm_nonfinite_samples == 0`, `peak <= 0.96`, audibly brighter spectral centroid at `Aah` (`vowel=0.75`) than `Mmm` (`vowel=0.0`), and distinct L/R stereo width (`L != R`).

### POS-02: Finnish SVS Choir Ensemble Plans Diverse Singers & Blends Stereo Choir
- **Given** a `finnish_svs` Voice configured with `choir_voices=4`, `choir_section="mixed"`, `choir_spread=0.7`.
- **When** `FinnishSVSEngine.render()` runs (verified both with mock executor unit tests and real `finnish_svs_v2` ear-check).
- **Then** 4 distinct singer jobs are executed sequentially with distinct seeds, section reference voices, symmetric stereo panning (`-0.70, -0.23, +0.23, +0.70`), micro-timing offsets, and `resolved_params["choir_voices"] == 4`, yielding true stereo choir output (`L != R`).

### POS-03: Voice Editor Choir Controls & `voice.update` CommandBus Round-Trip
- **Given** an editable `finnish_svs` Voice focused in Voice Editor.
- **When** executing `voice.update voice_vocal choir_voices=4 choir_section=female choir_spread=0.8` and rendering at `1219×686`.
- **Then** `default_params` stores `choir_voices=4, choir_section="female", choir_spread=0.8`, Voice Editor renders `voice_svs_choir_sel`, `voice_svs_section_sel`, and `voice_svs_spread_sl` with zero overlap, and setting `choir_voices=1` removes choir params cleanly.

### NEG-01: Invalid `choir_voices` / `choir_section` Fail Closed
- **Given** `voice.update voice_vocal choir_voices=99` or `choir_section=robots`.
- **Then** `CommandBus` returns `ok=False` with a clear validation error without mutating the Voice node.
