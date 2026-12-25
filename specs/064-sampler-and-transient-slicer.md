# SPEC-064 — Sampler & Transient Slicer (`sampler_v1`)

> Status: **Active** (`WRK-058`)
> Seam: `core/sampler.py`, `engine/sampler_engine.py`, `engine/bundle.py`, `engine/runner_mix.py`, `ui/server.py`, `ui/cmd/sampler.py`, `ui/cmd/shared.py`, `ui/cmd/phrase_voice_score.py`, `ui/gesso/sampler_editor.py`, `ui/gesso/{audio,midi_mic,editors_extra,handlers_editors,handlers_input}.py`

## 1. Problem & Goal

`WRK-054` records live microphone takes and audio clips directly into canonical `realization` nodes backed by `AudioBlobStore`, yet musicians cannot yet chop a recorded sound, vocal chop, or drum break by transients and play the slices back across a MIDI keyboard or Piano Roll as a first-class canonical `voice` instrument.

`SPEC-064` adds **`sampler_v1`** (`engine_id = "sampler"`):
1. Pure-stdlib canonical slice & sampler config model in `core/sampler.py` (`G06-core-boundary` clean, zero `v1` golden-fixture hash drift).
2. Fast local NumPy transient slicer & polyphonic sample-accurate `SamplerEngine` (`engine/sampler_engine.py`) supporting slice-pad mapping (`slices`) and pitched melodic playback (`chromatic`), per-slice pitch shift, reverse, gain, attack/release envelope, loop, and choke groups.
3. `< 1 ms` live MIDI keyboard/pad auditioning routed through the Mixer `Key: preview` FX chain (`SamplerLiveAuditionCache`).
4. Full `CommandBus` control (`sampler.*`), Undo/Redo, Gesso Voice Editor interactive waveform & slice pads UI, right-click `"◈ Slice to Sampler"` on audio takes, live Phrase/Track draft playback, and self-contained `project.bundle` portability.

## 2. Canonical Schema & Invariants

- **Zero Schema Version Bump (`super-studio-dag-v1`)**:
  - A Sampler instrument is a canonical `voice` node with:
    - `engine_id = "sampler"`
    - `model_ref = "sampler_v1"`
    - `role = "instrument"` (`forced_role_for_engine("sampler") == "instrument"`)
    - Source audio backed by content-addressed `AudioBlobStore`:
      - `timbre_ref_node_id`: optional source `realization` ID (tracked in `extract_structural_refs("voice")` / `rewrite_structural_refs("voice")`)
      - `timbre_ref_sha`: 64-hex SHA-256 of the source WAV in `audio/<sha>.wav`
      - `reference_audio_path`: optional relative path (`audio/<sha>.wav`) for portable resolution
    - `default_params["sampler"]`: normalized config dict (`core/sampler.py::normalize_sampler_config`):
      - `version`: `"sampler_v1"`
      - `play_mode`: `"slices"` (default) | `"chromatic"`
      - `base_pitch`: int `0..127` (default `36` = `C2`, maps `Slice i -> base_pitch + i` in `"slices"` mode)
      - `root_pitch`: int `0..127` (default `60` = `C4`, reference pitch in `"chromatic"` mode)
      - `active_slice`: int `>= 0` (selected slice for `"chromatic"` playback & UI inspector)
      - `loop_mode`: `"one_shot"` (default) | `"gate"` | `"loop"`
      - `sensitivity`: float `0.0..1.0` (default `0.45`)
      - `min_slice_ms`: float `15.0..2000.0` (default `60.0`)
      - `polyphony`: int `1..32` (default `16`)
      - `slices`: list of `1..64` normalized slice dicts:
        - `slice_id`: non-empty unique string (e.g. `"s_1"`)
        - `start_sec`: float `>= 0.0`
        - `end_sec`: float `> start_sec`
        - `pitch_semi`: float `-24.0..+24.0` (default `0.0`)
        - `reverse`: bool (default `False`)
        - `gain_db`: float `-24.0..+12.0` (default `0.0`)
        - `attack_ms`: float `0.0..500.0` (default `2.0`)
        - `release_ms`: float `1.0..2000.0` (default `15.0`)
        - `choke_group`: int `0..8` (default `0`, `0` = no choke)
        - `loop`: bool (default `False`)
        - `label`: string (default `"Slice <n>"`)

- **Invariants**:
  - **INV-1 (Zero `v1` Drift):** Non-sampler voices are untouched; all frozen `v1` golden fixtures retain identical `content_hash`.
  - **INV-2 (Core Boundary):** `core/sampler.py` uses Python stdlib only (`G06-core-boundary`).
  - **INV-3 (Click-Free & C¹ Smooth DSP):** Every slice applies at least a `1 ms` anti-click onset ramp, cosine release/choke fade (`6 ms` on choke cut), and `C¹`-smooth soft-clip protection above `0.95` (Trap `T03`).
  - **INV-4 (Deterministic & Portable):** Transient detection, slice rendering, and `sampler.to_phrase` are 100% deterministic; `audit_project()` and `bundle_project()` verify and package `timbre_ref_sha` audio blobs cleanly across folder moves and `.zip` exports.
  - **INV-5 (Live vs. Offline Parity):** Live MIDI pad audition, Piano Roll preview, Track draft playback, and `audio.render.sampler` offline realization share the exact same slice renderer (`render_slice_audio()`).

## 3. CommandBus Verbs (`ui/cmd/sampler.py`)

- `sampler.from_take <take_id> [name=...] [sensitivity=0.45] [min_ms=60] [mode=slices|chromatic] [base_pitch=36]`
- `sampler.from_file <wav_path> [name=...] [sensitivity=0.45] [min_ms=60] [mode=slices|chromatic] [base_pitch=36]`
- `sampler.slice <voice_id> [sensitivity=0.45] [min_ms=60] [max_slices=32]`
- `sampler.add_slice <voice_id> <sec>`
- `sampler.remove_slice <voice_id> <slice_idx>`
- `sampler.update_slice <voice_id> <slice_idx> [pitch=...] [reverse=true|false] [gain_db=...] [attack_ms=...] [release_ms=...] [choke=0..8] [loop=true|false] [start_sec=...] [end_sec=...] [label=...]`
- `sampler.update_config <voice_id> [play_mode=slices|chromatic] [base_pitch=...] [root_pitch=...] [loop_mode=one_shot|gate|loop] [sensitivity=...] [min_slice_ms=...] [active_slice=...]`
- `sampler.to_phrase <voice_id> [name=...] [quantize=0.25]`

## 4. Worked Examples (`POS` / `NEG`)

### `POS-01`: Transient Slicing a 4-Hit Drum Break & Rendering MIDI Pattern
- Given a 2.0 s synthetic 4-hit percussive WAV with sharp transients at `0.00 s`, `0.50 s`, `1.00 s`, `1.50 s` committed as a `realization` take `take_1`.
- Executing `sampler.from_take take_1 name="Break Slicer" sensitivity=0.45` creates voice `voice_s1` (`engine_id="sampler"`, `model_ref="sampler_v1"`, `timbre_ref_node_id="take_1"`, `timbre_ref_sha=<sha>`) with `4` detected slices aligned within `±25 ms` of `[0.0, 0.5, 1.0, 1.5]`.
- Rendering a phrase with MIDI notes `36, 37, 38, 39` produces audible stereo 48 kHz audio with clear energy peaks on every beat and deterministic SHA-256 across repeated renders.

### `POS-02`: Per-Slice Reverse, Pitch Shift, Choke Group & Chromatic Mode
- Updating slice `1` with `reverse=true pitch=7 attack_ms=5 release_ms=20 choke=1` and slice `2` with `choke=1`:
  - Slice `1` audio is time-reversed and transposed up a perfect fifth (`× 2^(7/12)` speed).
  - Triggering slice `2` while slice `1` is still sounding cuts slice `1` smoothly within `6 ms` (zero click).
  - Switching `play_mode=chromatic root_pitch=60` and playing `MIDI 72` plays the active slice one octave higher (`× 2.0` speed, half duration).

### `POS-03`: `< 1 ms` Live MIDI Audition Through `Key: preview` Mixer FX
- With a `preview` Mixer channel carrying an enabled FX module (e.g. `room` / `drive` / `eq3`) and a Sampler voice chambered on the Revolver:
  - `SamplerLiveAuditionCache.prewarm_voice()` warms all slice pads; subsequent `get_note_sample(..., pitch=36)` hits RAM in `< 1 ms` and reflects the `Key: preview` FX processing.

### `POS-04`: Self-Contained `project.bundle` Export & Folder Move
- Creating a Sampler voice via `sampler.from_file /tmp/ext_loop.wav`, running `project.bundle zip=true`, deleting `/tmp/ext_loop.wav`, and moving the project directory:
  - `audit_project()` reports `is_self_contained == True` and `missing_audio_blobs == []`.
  - Re-opening in `StudioApp` and rendering a phrase with the Sampler voice succeeds cleanly using `audio/<sha>.wav`.

### `NEG-01`: Fail-Closed Validation on Invalid Slice Parameters & Missing Source Audio
- `sampler.update_slice <v> 0 pitch=99` raises validation error (`pitch_semi` out of `[-24, +24]`).
- `sampler.remove_slice <v> 0` on a 1-slice sampler fails closed (cannot leave 0 slices).
- `sampler.add_slice <v> 999.0` (beyond audio duration) fails closed.
- Rendering a `sampler` voice whose source audio is unset or missing raises a clear `ValueError` before writing any blob.

### `NEG-02`: Invalid Take / Non-Sampler Voice Rejection
- `sampler.from_take phrase_1` fails closed (`Expected realization node`).
- `sampler.slice voice_piano` (a `stem_synth` voice) fails closed (`Voice is not a sampler voice`).
