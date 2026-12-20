# Spec 009: Lightweight Finnish Flow-Matching SVS + Zero-Shot Timbre (`WRK-006`)
- **Status:** approved (`WRK-006`)

## Problem & Scope

Our Stage 5 Dual-LoRA on ACE-Step 1.5 XL 4B delivers intelligible Finnish singing, but it has three structural limits for daily composing in Super Studio:
1. **Heavy monolith (~4B params):** Takes 11–25 s/clip on local Intel Arc XPU (28 GB) and blocks concurrent renders (`T06`).
2. **Implicit syllable alignment:** Must guess where Finnish syllables land on the guide audio, requiring strict `T01` (`[Chorus]`) and `T04` (1:1 note count) workarounds and still occasionally rushing or dropping words on complex rhythms.
3. **Timbre drift across songs:** Text-caption personas vary subtly from take to take instead of locking to one consistent artist timbre across a full album.

**Scope of `WRK-006`:** Build, train on Modal, and integrate a dedicated **~77M-parameter Conditional Flow-Matching SVS** (`engine/svs_planner.py`, `engine/svs_model.py`, `engine/svs_engine.py`, `engine/training/modal_svs_train.py`) with **built-in zero-shot reference timbre conditioning** and a **pretrained 44.1 kHz BigVGAN-v2 vocoder**:
1. **Pure-Python Score-to-Frame Planner (`engine/svs_planner.py`):**
   - Deterministically maps Super Studio `Phrase` (`notes + Finnish lyrics`) onto exact 86.13 Hz (`44100 / 512`) frame arrays `(ph_ids, ph_rel_pos, ph_log_dur, f0_hz, uv_mask, energy)` using `engine/finnish.py` + `FINNISH_IPA_VOCAB` (`55` tokens).
   - Implements singing-accurate phoneme timing: pre-beat onset consonant anticipation (up to `70 ms`), Finnish vowel-length & geminate duration weighting (`ː` = `1.7x`), smooth portamento pitch transitions (`35 ms`), and controllable sustained-note vibrato (`5.5 Hz`).
   - Also provides exact ground-truth frame rasterization (`rasterize_aligned_clip`) from `WRK-005a/b` manifests (`manifest.jsonl` + 100 Hz `.npz` F0/RMS shards) onto the identical 86.13 Hz mel grid.
2. **~77M Flow-Matching Acoustic DiT + Timbre Encoder (`engine/svs_model.py`):**
   - Pure PyTorch (`bf16`/`fp16`/`fp32`, runs identically on CUDA, Intel Arc XPU, and CPU with zero custom CUDA kernels).
   - 16-layer hybrid ConvNeXt+RoPE DiT (`d_model=512`, `n_heads=8`, SwiGLU, AdaLN-Zero) + 6M Timbre Encoder (global AdaLN vector + 16-token Perceiver cross-attention memory from a disjoint 2–6 s reference mel) + `mode_id` (`0=speech`, `1=singing`).
   - Predicts 128-bin log-mel velocity for pretrained **`nvidia/bigvgan_v2_44khz_128band_512x`** (0 vocoder training cost, `44.1 kHz` resampled to Super Studio's `48 kHz` output).
   - Naturally supports **zero-shot SVC** with the same weights by feeding `(aligned_phonemes, fcpe_f0, rms)` from any recorded vocal take plus a target artist `ref_mel`.
3. **Modal Training & Evaluation Harness (`engine/training/modal_svs_train.py`):**
   - Trains jointly on:
     - `/vol/aligned/finnish_vocal_hq` (`6,915` clips, `16.33 h`, `mode=0` — native Finnish phoneme/geminate/long-vowel precision + 100+ Finnish speaker timbres)
     - `/vol/aligned/finnish_distill_stage5` (`WRK-005b`, `mode=1` — 48 kHz Finnish singing formants, sustained notes, wide pitch ranges)
     - Optional `/vol/gtsinger` (`mode=1` — real human 48 kHz studio singing resonance & vibrato, projected onto shared IPA / F0 acoustic targets)
   - Trains with OT-CFM (`0.5 * L1 + 0.5 * MSE` masked velocity loss, logit-normal timesteps, 15% timbre/condition CFG dropout) on `L40S` / `A100-40GB` (`~100k–150k` steps, ~4–6 GPU-hrs, ~$9–$13).
   - Evaluates periodically on fixed Finnish singing benchmarks (*Musta Joulu* + *Katkarapukonsertto* tongue-twister + `piano.daw` C# major phrase) measuring **Whisper Finnish CER**, **FCPE `oct_fold` & `within_1_semitone`**, **speaker cosine similarity**, and **render latency**.
4. **Super Studio Engine Integration (`engine/svs_engine.py`):**
   - Implements the existing `AudioEngine` protocol (`engine_id = "finnish_svs"`) so `StudioRunner` and the 5-lens UI render deterministic Finnish vocals in `< 3 s` locally with zero changes to `core/`.

**Explicit Non-Goals:** Training a custom neural vocoder from scratch, modifying `core/` (pure DAG boundary `G06` stays untouched), or building multi-instrument stem synthesis (`WRK-007`).

## Contracts & Invariants

- **SVS-1 (Unified Mel & Frame Grid Constants):**
  - Vocoder checkpoint: `nvidia/bigvgan_v2_44khz_128band_512x` (`sr = 44100`, `n_mels = 128`, `n_fft = 2048`, `win_size = 2048`, `hop_length = 512`, `fmin = 0.0`, `fmax = 22050.0`, frame rate `= 44100 / 512 ≈ 86.1328 Hz`).
  - Both training rasterization (`rasterize_aligned_clip`) and inference planning (`plan_phrase_frames`) emit identical frame-aligned tensor shapes `[T]` / `[T, C]` on this exact grid.
- **SVS-2 (Deterministic Score-to-Frame Singing Physics):**
  - `plan_phrase_frames(notes, lyrics_text, duration_sec, ...)` guarantees:
    - Every frame `t ∈ [0, T)` receives a valid token ID in `FINNISH_IPA_VOCAB` (`0..54`) with `ph_rel_pos[t] ∈ [0.0, 1.0]`.
    - Long vowels (`ɑː..øː`) and geminate consonants (`Cː`) receive `>= 1.5x` the relative duration weight of corresponding short phonemes within the same note.
    - Onset consonants anticipate the note start by up to `70 ms` (clamped to never overlap the previous note's vowel nucleus), so the vowel nucleus lands cleanly on the musical beat.
    - Voiced frames have `f0_hz > 0` within `±35 cents` of the target note MIDI pitch (including vibrato); `<sil>` and unvoiced stops/fricatives (`p, t, k, s, ʃ, h, f`) have `uv_mask == 0` where appropriate during rests.
- **SVS-3 (Strict Disjoint Timbre Reference):**
  - During training, `ref_mel` MUST be sampled from a **different utterance** of the same `speaker_id` (or, for single-utterance speakers, a non-overlapping crop with `>= 0.5 s` guard gap; never the identical target window), preventing copy-paste leakage.
- **SVS-4 (Parameter, Memory & Latency Budget):**
  - Total acoustic model parameters MUST stay within `60M..95M` (`target ~77M`), loading in `< 1.0 GB` VRAM (`bf16`/`fp16`).
  - Local render latency for a 12-second vocal phrase (16 ODE steps + BigVGAN-v2) MUST stay `< 3.0 s` on local Intel Arc XPU (and run cleanly on CPU fallback).
- **SVS-5 (Acceptance Targets on Finnish Singing Benchmarks):**
  - Finnish singing Whisper CER `< 3.0%` on held-out phrases (*Musta Joulu*, *Katkarapukonsertto*, `piano.daw`).
  - Pitch fidelity `fcpe_oct_fold > 0.92` and `fcpe_within_1st > 0.88`.
  - Mandatory human ear-check on rendered 48 kHz WAVs before closing `WRK-006`.

## Worked Examples (Graduate Directly into `tests/test_svs_planner.py` & `tests/test_svs_model.py`)

- **POS-01 (Score-to-Frame Planning on Finnish Geminate & Long Vowel Phrase):**
  - Input: `lyrics = "[Chorus]\nKissa jäässä"` (4 syllables: `Kis-sa jääs-sä`) on 4 notes `[C4, D4, E4, G4]` (`0.5 s` each) over `duration_sec = 3.0`:
    - Produces `T = round(3.0 * 44100 / 512) = 258` frames.
    - All `ph_ids` are in `FINNISH_IPA_VOCAB`; `<sil>` covers leading/trailing rests; `æː` in `"jääs"` spans strictly more frames than short `æ` in `"sä"` on equal-duration notes; onset `k` starts up to `70 ms` before `note[0].start_sec`.
    - Median voiced F0 during each note matches the note's MIDI frequency within `±15 cents`.
- **POS-02 (Ground-Truth Rasterization Parity with `WRK-005a/b`):**
  - Input: an aligned record from `engine/training/alignment.py` (`phonemes` + 100 Hz `f0_hz` + `rms`) over `duration_sec = 2.0`:
    - `rasterize_aligned_clip` produces exact `T = 172` frames with zero `<pad>` tokens, monotonic `ph_rel_pos` resetting at each phoneme boundary, and log-F0 interpolated smoothly on voiced segments without smearing across unvoiced zeros.
- **POS-03 (Tiny-Config Forward & 16-Step ODE Sampling Smoke Test Offline):**
  - Instantiate `FinnishSVSModel(d_model=64, n_layers=2, n_heads=4, n_mels=128)` on CPU:
    - Training forward pass returns finite scalar OT-CFM velocity loss and non-zero gradients across `phoneme_emb`, `timbre_encoder`, and `dit_blocks`.
    - `sample_mel(..., steps=4, guidance_scale=2.0)` returns finite tensor `[B, T, 128]` matching exact target length `T`.
- **POS-04 (Production Config Parameter Budget Verification):**
  - `FinnishSVSConfig.default_80m()` builds a model whose total parameter count satisfies `65_000_000 <= n_params <= 90_000_000`.
- **NEG-01 (Syllable Overflow & Invalid Input Guards):**
  - `plan_phrase_frames` with empty notes or non-positive `duration_sec` raises `ValueError`.
  - When syllables outnumber notes (`T04` overflow), `plan_phrase_frames` emits an explicit warning in the returned `SVSPlan` and evenly subdivides the final note rather than crashing or silently dropping lyrics.
- **NEG-02 (Disjoint Reference Guard):**
  - `sample_disjoint_ref_crop(target_start, target_end, clip_dur, ref_dur)` raises `ValueError` (or falls back to null timbre embedding) if no non-overlapping window exists, never leaking target audio into `ref_mel`.

## Blind Spots

- **Speech-to-singing domain gap:** 80%+ of training hours come from Finnish speech (`16.33 h`) rather than real human Finnish studio singing (`~2–3 h` distilled from Stage 5 + GTSinger multilingual singing). Automated CER and pitch metrics cannot guarantee natural high-note singing timbre or authentic vibrato — human ear-checks on soprano/tenor sustained notes and *Katkarapukonsertto* are mandatory before marking `WRK-006` done.
- **Pretrained BigVGAN-v2 formant/breath coloration:** BigVGAN-v2 is frozen by default; if ear-checks reveal slight metallic sheen on breathy whisper/falsetto passages, an optional short (`~1.5 hr` L40S, ~$3) BigVGAN fine-tune on our 44.1 kHz vocal pool can be added as a follow-up without changing the SVS architecture.
- **Deterministic score-to-frame micro-timing:** Rule-based pre-onset consonant anticipation (`<= 70 ms`) and synthetic vibrato sound clean and controllable, but slightly less expressive than a human singer's rubato; Stage 2 can add a tiny (~2M) optional duration/F0 residual predictor on top of the exact same acoustic DiT.
