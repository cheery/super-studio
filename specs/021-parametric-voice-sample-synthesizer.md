# SPEC-021 — Parametric Voice Sample Synthesizer & Timbre Designer (`WRK-024`)

- **Work item:** `WRK-024`
- **Status:** Verified (shipped)
- **Depends on:** `specs/009-finnish-flow-matching-svs.md`, `specs/016-revolver-selection-and-kind-editors.md`, `specs/019-complete-mixer-console-and-channel-inspector.md`

## Problem & Scope

Zero-shot SVS 2.0 (`finnish_svs_v2`) currently relies on pre-recorded human reference clips (`models/voices/` or dropped `.wav`/`.flac` files), limiting musicians to existing singers. To invent brand-new, non-existing singers — or finely sculpt vocal tract length, tessitura, breathiness, grit, warmth, and brightness of an existing reference — musicians need a deterministic, DAG-tracked **Parametric Voice Sample Synthesizer & Timbre Designer** wired directly into the Voice Editor.

### Architecture & Module Boundaries

1. **Pure NumPy Voice Sample Synthesizer & Spectral Vocal-Tract Sculptor (`engine/voice_designer.py`)**:
   - Zero `torch` or `scipy` dependency (runs in `< 250 ms` on CPU via pure NumPy FFT + biquad/resonator DSP, offline-testable everywhere).
   - **Three Synthesis Modes** (all output clean 48 kHz dry studio audio peak-normalized to `0.89` `-1 dBFS` matching `BUG-016`'s `prepare_reference_mono` distribution):
     - **`synth` (From-Scratch Non-Existing Singer)**: Generates a 5.0 s dry Finnish vowel-sweep singing phrase (`a → e → i → o → u → ä → ö → a`) using a physical Rosenberg/LF glottal pulse train with pitch-synchronized vibrato + cascade 5-formant vocal-tract resonators (`F1..F5`) scaled continuously by `formant_shift`, `pitch_bias`, `breathiness`, `grit`, `brightness`, `nasality`, and `warmth`.
     - **`sculpt` (Single-Reference Vocal-Tract Sculptor)**: Loads a base voice clip (`source_a`, from `models/voices/` or any WAV/FLAC path), applies independent STFT spectral-envelope formant warping (`formant_shift` in `-6..+6 st`), pitch-compensated tessitura shifting (`pitch_bias` in `-12..+12 st`), envelope-tracked aspirated breathiness (`breathiness` in `0..1`), ventricular vocal-fold grit (`grit` in `0..1`), spectral tilt + singer's formant presence (`brightness` in `-1..+1`), nasal coupling (`nasality` in `-1..+1`), and chest warmth (`warmth` in `-1..+1`).
     - **`morph` (Dual-Voice Spectral Timbre Morph)**: Aligns and blends two voice references (`source_a`, `source_b`, `morph` in `0..1`) in log-magnitude STFT spectral-envelope space (combining vocal tract envelopes + harmonic balance without muddy double-pitch echo), then applies the full parametric sculpting chain.
   - **Built-in Character Presets**: `custom`, `ethereal`, `smoky`, `basso`, `crisp_pop`, `androgynous`, `gritty_rock`.
   - **Voice Library Discovery (`list_voice_library()`)**: Scans `models/voices/` deterministically for `.wav`/`.flac` singer references.

2. **DAG Provenance & Recompute (`engine/runner.py`, `ui/server.py`)**:
   - `StudioRunner.synthesize_voice_reference(graph, voice_id, ...)` synthesizes the 48 kHz dry reference WAV, stores it in `AudioBlobStore`, derives an immutable `realization` node (`Derivation(command="voice.synthesize_ref", inputs=..., params=...)`), and updates `voice.payload` (`timbre_ref_node_id`, `timbre_ref_sha`, `reference_audio_path` pointing to the blob store path) so `finnish_svs` immediately clones the invented singer!
   - `StudioRunner._recompute_single_stale` handles `voice.synthesize_ref` so recomputing stale voice refs is deterministic and lossless.
   - Changing a voice's synthesized reference automatically marks downstream `audio.render.*` takes stale via `ProvenanceGraph`.

3. **Command Bus (`ui/commands.py`) & Gesso Voice Designer Modal (`ui/gesso_app.py`)**:
   - Typed 1-line command:
     `voice.design <voice_id> [mode=synth|sculpt|morph] [source_a=...] [source_b=...] [morph=0.5] [formant=0] [pitch=0] [breath=0.15] [grit=0.08] [bright=0] [nasal=0] [warmth=0] [vib=18] [duration=5.0] [seed=42]`
   - **Gesso Voice Editor**:
     - Adds **`🎙 Designer`** button on the Voice Editor toolbar and inside the Zero-Shot Reference Audio panel, plus **`▶ Audition Ref`** when the active voice has a reference clip!
     - Floating `z_layer=10` / `layer=10` **Parametric Voice Timbre Designer** modal with Mode tabs (`Synth` / `Sculpt` / `Morph`), scrollable `Source A` / `Source B` voice library dropdowns, 7 precision sliders (`Formant`, `Pitch`, `Breath`, `Grit`, `Bright`, `Warmth`, `Morph`/`Nasal`), 1-click character presets, and **`✦ Synthesize & Bind`** + **`▶ Audition`** buttons.

## Invariants & Worked Examples

1. **POS Example 1 — Pure Synthetic Non-Existing Singer (`mode="synth"`):**
   - Synthesize two voices from scratch with identical seed: Voice A (`formant=-3.5, pitch=-6, warmth=0.6, grit=0.35`, deep gritty bass) and Voice B (`formant=+3.5, pitch=+7, breath=0.45, bright=0.5`, airy bright soprano).
   - Assert both produce finite 48 kHz audio peak-normalized to `~0.89`, duration `~5.0 s`, zero NaNs, and Voice B's spectral centroid is strictly higher than Voice A's (`centroid_b > centroid_a * 1.35`).
2. **POS Example 2 — Single-Reference Sculpting & Dual-Voice Morphing (`mode="sculpt"` & `mode="morph"`):**
   - Generate two distinct synthetic base WAVs (`ref_a.wav`, `ref_b.wav`), run `sculpt` with `formant_shift=+3.0, brightness=+0.6` and `morph` with `morph=0.5`, and assert spectral centroid shifts monotonically upward under positive formant shift and `morph=0.5` lands spectrally between `source_a` and `source_b`.
3. **POS Example 3 — End-to-End DAG Binding, Staleness & Gesso `🎙 Designer` Modal:**
   - Open Voice Editor in `HeadlessSession`, click `btn_open_voice_designer`, click preset `btn_vd_preset_smoky`, click `btn_vd_synth`, and assert a derived `voice.synthesize_ref` `realization` node is created in the DAG, bound to the active `voice` (`timbre_ref_node_id`, `timbre_ref_sha`, existing WAV `reference_audio_path`), and persisted with full Undo/Redo!
4. **NEG Example 4 — Parameter Validation:**
   - Invalid `mode="bogus"`, `formant_shift=25.0`, or `mode="sculpt"` without a valid existing `source_a` file raises `ValueError` / `FileNotFoundError`.

## Blind Spots

- Pure NumPy STFT formant warping + LF glottal synthesis is fast (`< 250 ms`) and crisp for timbre-encoder reference conditioning, though its raw vowel sweep sounds slightly stylized compared to a live studio vocalist; its primary role is steering `finnish_svs_v2`'s `ZeroShotTimbreEncoder` into novel, reproducible timbral territories (and sculpting/morphing real studio references cleanly).
- `audio.render.finnish_svs` live GPU ear-check requires the `acestep` conda env (`torch` + Intel Arc XPU); unit tests verify the DSP acoustics, spectral shifts, DAG provenance, and headless UI end-to-end offline.
