# SPEC-072 — Stem Synth v2: Expressive Neural Drums, Native Polyphonic MPE Pitch-Bend & Cross-Element Context Conditioning (`WRK-007-full`)

- **Card:** `WRK-007-full`
- **Status:** In Progress (2026-12-25)
- **Boundary:** Backward-compatible planner/model upgrades (`engine/stem_planner.py`, `engine/stem_model.py`), warm-started Modal `L40S` training pipeline (`engine/training/modal_stem_v2.py`), local inference worker + Track sibling-context extraction (`engine/stem_worker.py`, `engine/stem_engine.py`, `engine/runner.py`), and fail-closed Voice Editor controls (`ui/cmd/phrase_voice_score.py`, `ui/gesso/{editors_extra,handlers_editors}.py`).

## Problem Statement

`stem_synth_v1.pt` (`WRK-007-light`) synthesizes 12 pitched instruments from a discrete 88-key MIDI grid, leaving three major musical gaps:
1. **No Neural Drums & Percussion:** GM drum kits (ghost notes, rimshots, closed/open hi-hat sizzle, tom fills, crashes, rides, triangles/percussion) were explicitly excluded (`map_gm_program_to_stem_class(..., is_drum=True) -> None`).
2. **No Native Polyphonic MPE Continuous Pitch:** `SPEC-026` Note Shells (`slide`, `vibrato`, `fall`) had to be approximated via post-render DSP phase-vocoder warping instead of natively driving the acoustic model with continuous per-key pitch deviations (`pitch_frac`) and continuous solo `f0_hz`.
3. **No Cross-Element Context Conditioning:** Each stem rendered in total acoustic isolation without hearing sibling band instruments (e.g., drums locking pocket/fills to bass & piano, or bass/piano/strings locking tone & dynamics to drums and vocals).

## Architecture & Backward-Compatibility Contract

1. **13-Class Instrument Taxonomy (`engine/stem_planner.py`):**
   - `STEM_INSTRUMENTS_V1` (12 pitched classes `0..11`) preserved verbatim; `STEM_INSTRUMENTS` appends `"drums"` at index `12` (`n_instruments = 13`).
   - `map_gm_program_to_stem_class(program_num, is_drum=False, *, allow_drums=False)` returns `None` when `allow_drums=False` (preserving `SPEC-011 NEG-01` compatibility!) and `"drums"` when `is_drum=True, allow_drums=True`.
   - `resolve_stem_instrument(text)` resolves drum/percussion names (`drums`, `kit`, `percussion`, `snare`, `kick`, `cymbal`, `triangle`) to `"drums"`.
   - Drum rasterization (`is_drum=True`) maps GM Drum MIDI keys (`21..108`, covering kick `36`, rimshot `37`, snare `38/40`, hats `42/44/46`, toms `41..50`, crashes/rides `49..59`, percussion/triangle `60..87`) with crisp percussive onset/decay envelopes onto the exact `[T, 268]` grid.
2. **Native Polyphonic MPE Pitch-Bend Conditioning (`mpe_cond: [B, T, 90]`):**
   - Channels `0..87`: per-key continuous pitch offset `pitch_frac ∈ [-1.0, +1.0]` semitones (scaled by `1/2.0` so up to `±2` semitones fit smoothly in `[-1, +1]`) computed directly from `SPEC-026` `slide`/`vibrato`/`fall` Note Shells at inference and from `torchfcpe` continuous `f0_hz` on solo URMP stems + MIDI pitch-wheel during training.
   - Channel `88`: global continuous pitch deviation (for solo/monophonic instruments).
   - Channel `89`: `has_mpe ∈ {0, 1}` availability mask.
   - Projected via **zero-initialized** `self.mpe_proj = nn.Linear(90, d)` when `cfg.use_mpe=True` (`0.00e+00` identity vs `v1` at step 0!).
3. **Cross-Element Context Conditioning (`context_mel: [B, T, 128]`):**
   - Time-aligned BigVGAN-v2 128-mel of the sibling band mix (`mix - target_stem` during Slakh2100 training; rendered sibling Track clips during local Super Studio inference), normalized identically via `self.normalize_mel(context_mel)`.
   - Projected via **zero-initialized** `self.context_proj = nn.Sequential(nn.Linear(129, d), nn.SiLU(), nn.Linear(d, d))` (final linear zero-initialized -> `0.00e+00` identity vs `v1` at step 0!) taking `[norm_context_mel, has_context]` and added residually into `cond_h` before `cond_convs`.
   - Trained with `context_drop_prob = 0.35` so both context-locked band rendering AND solo rendering stay crisp.
4. **Local XPU Memory Budget (`Trap T05`):**
   - ~62M params (~1.25 GB VRAM fp16/bf16 on Intel Arc XPU), fitting comfortably alongside `FinnishSVSModel` (~79M, 0.7 GB) and shared `BigVGAN-v2` (0.4 GB).
5. **Super Studio Integration & Zero `v1` Hash Drift:**
   - `voice.default_params["stem_context"]` (bool, omitted when `False` -> zero `v1` fixture drift!) enables automatic sibling-Track context mix conditioning in `engine/runner.py` & `engine/stem_engine.py`.
   - `engine/stem_engine.py` automatically prefers `models/stem_synth_v2.pt` when present (`model_ref` unset or `stem_synth_v2`) while keeping `stem_synth_v1.pt` 100% loadable.
   - Voice Editor adds `"drums"` to the Stem Synth instrument picker + `stem_synth_v2` model option + **`✦ Band Context`** toggle.

## Worked Examples (`POS` / `NEG`)

### `POS-01`: Zero-Init Warm-Start Identity & Neural Drums + MPE + Context Forward Pass
- **Input:** Load a `v1` (`12`-class, `use_mpe=False, use_context=False`) state_dict into a `v2` (`13`-class, `use_mpe=True, use_context=True`) `StemFlowModel` with zero-initialized `mpe_proj` & `context_proj`.
- **Expected:** Bit-exact `0.00e+00` output difference on all 12 pitched instruments at step 0; accepts `inst_id=12` (`drums`), `mpe_cond [B, T, 90]`, and `context_mel [B, T, 128]` cleanly with finite `compute_cfm_loss()` gradients and `sample_mel()` output.

### `POS-02`: `SPEC-026` Note Shell → Native MPE `pitch_frac` Rasterization & Drum Rasterization
- **Input:** Violin phrase with `slide` (`+2 st`) + `vibrato` (`±35c`) Note Shells, and a Drum phrase with kick (`36`), ghost snare (`38`, `vel=32`), open hat (`46`), and triangle (`81`).
- **Expected:** `plan_stem_frames()` emits non-zero `mpe_cond` continuous pitch trajectories matching the slide & vibrato shells (`has_mpe == 1.0`), and `is_drum=True` rasterizes crisp drum hits across all 4 GM drum keys without failing.

### `NEG-01`: Backward Compatibility & Fail-Closed Validation
- **Input:** `map_gm_program_to_stem_class(0, is_drum=True)` (default `allow_drums=False`) and invalid `voice.update voice_piano stem_context=maybe`.
- **Expected:** `map_gm_program_to_stem_class` preserves `None` default (`SPEC-011 NEG-01`), and `voice.update` fails closed without mutating the voice.
