# Spec 011: `WRK-007-light` — Lightweight ~58M Polyphonic MIDI-to-Stem Flow-Matching Synth

- **Status:** approved *(requested by user for remaining Month-2 Modal budget; `WRK-007-full` cross-element context + drums deferred to next month)*
- **Work Card:** `WRK-007-light`
- **Depends On:** `specs/009-finnish-flow-matching-svs.md`, `engine/svs_model.py` (`BigVGAN-v2 44.1 kHz / 128-mel` shared vocoder & `HybridDiTBlock` primitives)
- **Core Boundary:** All ML/audio code lives strictly in `engine/` and `engine/training/`; `core/` remains 100% pure Python (`G06-core-boundary`).

---

## 1. Motivation

Currently, rendering dry instrumental backing stems (Piano, Upright Bass, Strings, Guitar) relies on ACE-Step 1.5 Stage 2 XL (`4B`, `~16 GB VRAM`, `8–35 s/clip`), which:
- Cannot reside in 28 GB Arc XPU VRAM concurrently with SVS (`T06`),
- Occasionally drifts harmonically on sustained pads/pianos (`chroma` / `oct_fold` variance), and
- Forces shorter section clips rather than seamless long-form instrumental stems.

`WRK-007-light` replaces 4B full-song diffusion for single dry instruments with a dedicated **~58M Polyphonic MIDI-to-Stem Flow-Matching Synthesizer** trained on sample-accurate MIDI+Audio stems already stored on Modal `daw-instrument-vol` (`/vol/slakh2100/train` + `/vol/urmp`).

---

## 2. Canonical Instrument Taxonomy & MIDI Piano-Roll Seam

### Seam A — Pure-Python Planner & Dataset Prep (`engine/stem_planner.py`)
Zero heavy ML imports (`numpy` + stdlib only, `< 1 s` offline-testable).

1. **12 Canonical Instrument Classes (`STEM_INSTRUMENTS`):**
   - `0: piano`, `1: electric_piano`, `2: acoustic_guitar`, `3: electric_guitar`, `4: bass`,
     `5: violin`, `6: cello`, `7: strings`, `8: woodwind`, `9: brass`, `10: organ`, `11: synth_pad`.
   - Deterministic mappers:
     - `map_gm_program_to_stem_class(program_num: int, *, is_drum: bool = False) -> str | None` (`is_drum=True` returns `None` — excluded cleanly in `WRK-007-light`).
     - `map_urmp_code_to_stem_class(code: str) -> str | None` (`vn/va→violin`, `vc→cello`, `db→bass`, `fl/ob/cl/bn/sax→woodwind`, `tpt/hn/tbn/tba→brass`).
     - `resolve_stem_instrument(caption_or_ref: str) -> str` (maps Super Studio Voice names/captions like `"Acoustic Piano"` or `"Warm Strings"` to one of the 12 canonical classes).
2. **Polyphonic 88-Key Frame Representation at `86.13 Hz` (`512 / 44100`):**
   - Keys: `MIDI 21 (A0)` through `MIDI 108 (C8)` (`STEM_N_KEYS = 88`, out-of-range notes folded by octave into `[21, 108]`).
   - Output `StemRollFeatures`:
     - `active_vel [T, 88]` (`float32` in `[0, 1]`): active note velocity while held.
     - `onset_imp [T, 88]` (`float32` in `[0, 1]`): sharp attack impulse (`1.0` on onset frame, `0.55` frame+1, `0.25` frame+2) for crisp piano hammers, plucked strings, and bow starts.
     - `note_age [T, 88]` (`float32` in `[0, 1]`): `tanh(elapsed_sec / 1.0)` while note is active (models acoustic piano decay vs. sustained bowed strings).
     - `global_feats [T, 4]`: `[min(1.0, n_active / 8.0), mean_pitch_norm, float(n_active > 0), phrase_pos_frac]`.
     - Total frame conditioning width: `STEM_COND_DIM = 88 * 3 + 4 = 268`.
   - **Natural Release Tail Support:** Extending `duration_sec = core_dur + tail_sec` naturally leaves `active_vel = 0` over `[core_dur, core_dur + tail_sec]`, allowing the model to synthesize natural acoustic resonance decay without hard cuts.
3. **URMP & Slakh2100 Parsers:**
   - `parse_urmp_notes_txt(text: str)` parses 3-column `onset_sec \t freq_hz \t duration_sec` into MIDI note events (`pitch = round(69 + 12 * log2(freq_hz / 440))`).
   - Pure-Python Standard MIDI File (SMF) parser (or `mido`/`pretty_midi` on Modal) extracts exact note `(start_sec, end_sec, pitch, velocity)` from Slakh2100 `MIDI/S*.mid`.

### Seam B — `StemFlowModel` (~58M params, `engine/stem_model.py`)
Reuses `HybridDiTBlock`, `ZeroShotTimbreEncoder`, `SinusoidalTimestepEmbed`, `ConvNeXt1DBlock`, and `extract_bigvgan_mel` from `engine/svs_model.py` (`44.1 kHz / 128-mel`, frozen NVIDIA BigVGAN-v2 vocoder).

- **Architecture (`StemFlowConfig.default_60m()`):**
  - `n_instruments = 12`, `cond_dim = 268`, `n_mels = 128`
  - `d_model = 512`, `n_layers = 10`, `n_heads = 8`, `ffn_hidden = 1368`, `adaln_bottleneck = 256`
  - `timbre_layers = 4`, `timbre_tokens = 16`, `cross_attn_every = 2`
  - Condition encoder: `Linear(268, 512)` + `2x ConvNeXt1DBlock(512, k=7)` + `LayerNorm`
  - Global AdaLN vector: `time_emb(t) + inst_emb(instrument_id) + timbre_vec`
  - **Parameter Count:** `~58.5M` (`~225 MB` FP32 checkpoint, `< 1.2 GB` VRAM in BF16 on Intel Arc XPU!).
- **Loss & CFG:**
  - Masked OT-CFM hybrid `0.5 * L1 + 0.5 * MSE` with logit-normal timesteps, upweighting active-note + onset frames (`1.5x`).
  - `cfg_drop_prob = 0.20` on `timbre` (allows both zero-shot reference timbre cloning AND unconditional `instrument_id`-only rendering!).
  - `inst_drop_prob = 0.10` for clean classifier-free guidance (`guidance_scale = 2.0`).

### Seam C — Local Pluggable Engine (`engine/stem_engine.py`, `engine/stem_worker.py`)
- Implements Super Studio's `AudioEngine` protocol (`engine_id = "stem_synth"`), registered in `StudioRunner` and `ui/server.py`.
- Uses its own `_STEM_RENDER_LOCK` (runs concurrently with `finnish_svs` in `< 2.5 GB` total VRAM!).
- Supports **seamless long-form chunking** (`chunk_sec = 20.0`, `overlap_sec = 2.0`, half-cosine overlap-add) so a 12-bar, 32-bar, or full 2-minute backing stem renders continuously with zero seams.
- Honors `params["tail_sec"]` and emits `oct_fold`, `chroma_cosine`, and `gen_sec` metrics on every `Realization`.

---

## 3. Worked Examples (POS & NEG)

### POS-01: Polyphonic D-Minor Piano Chord + Release Tail
- **Input:** 4-note Dm chord `(50, 57, 62, 65)` at `[0.0s, 2.0s]` with `velocity=0.8`, `duration_sec=2.0`, `tail_sec=1.5` (`total=3.5s`).
- **Expected Output:**
  - `active_vel` has exact value `0.8` on keys `[29, 36, 41, 44]` (indices `pitch - 21`) during `0..2.0s` and `0.0` during `2.0..3.5s`.
  - `onset_imp` peaks at `1.0` on frame `0` for all 4 keys and decays to `0.0` by frame `4`.
  - `global_feats[:, 0]` equals `4/8 = 0.5` during `0..2.0s` and `0.0` during the tail.

### POS-02: URMP Frequency-to-MIDI Parsing & Slakh2100 Taxonomy
- **Input:** URMP line `"4.778\t440.000\t0.500"` (`vc`) and Slakh `program_num=48, is_drum=False`.
- **Expected Output:**
  - URMP note parses to `pitch=69 (A4)`, `start_sec=4.778`, `end_sec=5.278`, class `"cello"`.
  - Slakh stem maps to class `"strings"`.

### NEG-01: Drums Excluded in `WRK-007-light`
- **Input:** Slakh stem `program_num=128, is_drum=True`.
- **Expected Output:** `map_gm_program_to_stem_class(128, is_drum=True)` returns `None` (cleanly skipped during pre-cache, never mapped to a pitched instrument!).

### NEG-02: Extreme MIDI Pitch Folding & Empty Phrase Safety
- **Input:** MIDI pitch `12` (below A0=21) and MIDI pitch `120` (above C8=108).
- **Expected Output:** Safely octave-folded into `[21, 108]` (`24` and `108`) with zero index errors; empty note list raises `ValueError`.

---

## 4. Modal Training Budget & Verification Plan

1. **Offline Tests (`tests/test_stem_synth.py`):** Verify `POS-01`, `POS-02`, `NEG-01`, `NEG-02`, `StemFlowModel` forward/loss/sample shapes, deterministic seed reproducibility, and `StemSynthEngine` mock execution through `StudioRunner`.
2. **Modal Stage 1 (`preprocess_stems`, `4× L4`, ~10 min, ~$0.55):** Pre-cache `/vol/slakh2100/train` + `/vol/urmp` into `/vol/stem_cache/stem_v1` (BigVGAN-v2 128-mels + sparse note lists -> exact 88-key rolls on the fly, zero bloat!).
3. **Modal Stage 2 (`train_stem`, `1× L40S`, 25,000 steps, ~65 min, ~$2.20):** Train `StemFlowModel` (~58.5M) with stratified instrument sampling + EMA `0.999` -> `/vol/runs/stem_synth_v1/{best,final}`.
4. **Modal Stage 3 (`eval_stem`, `1× L4`, ~2 min, ~$0.05):** Render Piano, Bass, Strings, Cello, Acoustic Guitar benchmarks + compute `chroma_cosine` (`target > 0.90`) + download locally for ear-check & full **100% Super-Instrument 2.0** (SVS `v2` + Stem Synth `v1`) render of *"Yön Kirkas Kaiku"*!
