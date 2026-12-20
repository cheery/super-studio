# Spec 010: SVS 2.0 `v2` — Human-Singing Fine-Tune & Flow-Matching F0/Duration Expression

- **Status:** approved *(requested by user after live 2-minute A/B ear-check on `yon_kirkas_kaiku_SVS_40k.wav`)*
- **Work Card:** `WRK-006` (v2 milestone)
- **Depends On:** `specs/008-finnish-alignment-and-f0.md`, `specs/009-finnish-flow-matching-svs.md`
- **Core Boundary:** Pure PyTorch/NumPy modules live strictly in `engine/` and `engine/training/`; `core/` remains 100% pure Python (`G06-core-boundary`).

---

## 1. Motivation & Root Cause from `v1` Ear-Check

Live ear-checks on `v1` (`finnish_svs_v1`, 78.9M) revealed two clear facts:
1. **`heldout_gt_timing.flac` sounded completely human** — proving the 78.9M hybrid ConvNeXt+RoPE acoustic model and BigVGAN-v2 vocoder already have natural human voice capacity.
2. **In the 2-minute mix (*"Yön Kirkas Kaiku"*), `v1` worked surprisingly well musically**, with `94.35%` `oct_fold`, `6.9 cents` median pitch error, dry mix-ready timbre, and `3.47 s/clip` warm XPU latency — **but still carried a slight machine-like edge** from two upstream causes:
   - **Data ratio (`86%` Finnish speech / `14%` synthetic Stage 5 singing):** Sustained notes still inherit slightly speech-like formants rather than studio human singing resonance and breathiness.
   - **L1-averaged MIDI expression (`SingingExpressionPredictor`, 612k):** L1/L2 regression averages stochastic vibrato phases (`+35c` vs `-35c`) toward `0 cents` (flat pitch) and leaves phoneme timing on deterministic rules.

`v2` fixes both causes cleanly without breaking `v1` checkpoints, `FINNISH_IPA_VOCAB` (55 tokens), or Super Studio's DAG schema.

---

## 2. Architecture & Shared Seams

### Seam A — Cross-Lingual GTSinger Preprocessor (`engine/training/gtsinger_prep.py`)
Prepares `/vol/gtsinger` (48 kHz dry studio human singing across `English`, `German`, `Italian`, `Spanish`, 10 studio singers) into `/vol/svs_cache/gtsinger_v2` using the **exact same `FINNISH_IPA_VOCAB` (55 tokens)** and **exact same BigVGAN-v2 128-bin mel stats (`mel_mean = -6.23993`, `mel_std = 3.09299`)** as `v1`.

- **Strict Corpus Hygiene:**
  - **Exclude** any clip under `Paired_Speech_Group` (speech) or `Pharyngeal` (pinched timbre).
  - Keep `Control_Group`, `Breathy_Group`, `Vibrato_Group`, `Glissando_Group`, `Mixed_Voice_and_Falsetto`, `Mixed_Voice_Group`, `Falsetto_Group`.
  - Tag `singing_method` (`"pop"` vs `"bel canto"`); upweight `"pop"` 3:1 over `"bel canto"` in acoustic fine-tuning.
- **Zero-Pollution Finnish Phoneme Mapping + Loss Masking:**
  - Every frame emits a `phoneme_ids[T]` token in `0..54` AND a boolean `acoustic_loss_mask[T]` (`1` for acoustically valid shared IPA phones, `0` for `<unk>` foreign phones).
  - **English (`ph`/`ph_start`/`ph_end` ARPAbet):**
    - Shared IPA mapped faithfully: `AA→ɑ`, `AE→æ`, `EH→e`, `IY→i`, `OW→o`, `UW→u`, `P→p`, `T→t`, `K→k`, `B→b`, `D→d`, `G→ɡ`, `F→f`, `V→ʋ`, `S→s`, `HH/H→h`, `M→m`, `N→n`, `NG→ŋ`, `L→l`, `Y→j`, `<AP>→<br>`, `<SP>→<sil>`.
    - Foreign English phones (`TH, DH, SH, ZH, CH, JH, R, ER, IH, UH, AH, AO, EY, AY, AW, OY, W, Z`) map to `<unk>` (`id=3`) with `acoustic_loss_mask = 0` so English rhotics/schwas **never** corrupt Finnish vowel/consonant articulation!
  - **Italian & Spanish (`MMS_FA` on words):**
    - Pure cardinal vowels `a→ɑ, e→e, i→i, o→o, u→u`, rolled `r→r`, shared consonants `p,t,k,b,d,g,m,n,l,s,f,v→ʋ`, plus Italian geminates (`ll→lː, tt→tː, nn→nː, ss→sː, mm→mː, pp→pː, kk→kː`). Foreign/ambiguous letters (`c/g` before `e/i`, `z`, `ñ`, `j` in Spanish) map to `<unk>` (`acoustic_loss_mask = 0`).
  - **German (`MMS_FA` on words):**
    - `ü→y, ö→ø, a→ɑ, e→e, i→i, o→o, u→u`, shared consonants `p,t,k,b,d,g,m,n,l,s,f,h,j,v/w→ʋ`; German `r`, `ä`, `ch`, `sch`, `z` map to `<unk>` (`acoustic_loss_mask = 0`).
- **True Score-MIDI Export for Expression Training:**
  - Every cached GTSinger `.npz` stores `score_midi_hz[T]`, `note_pos_frac[T]`, `note_dur_sec[T]`, `time_since_onset[T]`, `time_to_offset[T]`, `prev_midi_delta[T]`, `next_midi_delta[T]`, `is_note_active[T]` computed directly from the human-annotated `note`/`note_start`/`note_end` arrays (falling back to quantized `f0_hz` only if `note` is empty).

### Seam B — `v2` Human-Singing Acoustic Fine-Tune (`finnish_svs_v2`)
- **Base Weights:** Initialized from `/vol/runs/finnish_svs_v1/best/model.pt` (`step 35,000`, `val_loss = 0.1949`).
- **Stratified Per-Batch Sampling (Zero Finnish Catastrophic Forgetting):**
  - `45%` Finnish Stage 5 singing (`/vol/svs_cache/fi_svs_v1`, `source == finnish_distill_stage5`)
  - `30%` GTSinger real 48 kHz human singing (`/vol/svs_cache/gtsinger_v2`, `pop` 3:1 over `bel canto`, loss masked on `<unk>`)
  - `25%` Finnish HQ speech (`/vol/svs_cache/fi_svs_v1`, `source == finnish_vocal_hq`, preserves native Finnish phonology & speaker diversity)
- **Schedule:** `12,000` steps on `L40S` (`batch_size=32`, `lr=8e-5` cosine to `1e-5`, 500-step warmup, `ema_decay=0.999`), eval checkpoints at `4k`, `8k`, `12k`.
- **Masking Invariant:** OT-CFM acoustic loss computes `effective_mask = frame_mask & acoustic_loss_mask` so foreign `<unk>` phones in GTSinger still receive valid context in attention/ConvNeXt without pulling Finnish phoneme embeddings off-target.

### Seam C — Flow-Matching F0 & Phoneme-Duration Expression (`engine/svs_flow_expression.py`)
Replaces L1-averaged expression with two compact OT-CFM predictors (~4.7M params total, `< 0.08 s` inference on Arc XPU):

1. **`FlowDurationPredictor` (~1.1M params, phoneme-level OT-CFM):**
   - 4-layer 1D ConvNeXt + RoPE Transformer (`d_model=192`, `n_heads=4`) operating on phoneme sequences (`N <= 256`).
   - Conditioned on `[phoneme_id, is_vowel, is_long, is_onset, is_coda, rule_dur_log, note_dur_log, pos_in_syllable, prev_gap_log, pitch_norm]`.
   - Predicts per-phoneme **log-duration residual** `r_i = clip(log((actual_dur + 0.01) / (rule_dur + 0.01)), -0.7, +0.7)`.
   - **Beat-Lock Normalization Invariant:** Within each MIDI note (syllable), adjusted phoneme durations are re-normalized to match the exact note window `[note_start, note_end]` (while allowing pre-beat onset anticipation to flex cleanly by `±25 ms`), guaranteeing **zero cumulative tempo drift** in multi-track Super Studio arrangements!
2. **`FlowF0ExpressionPredictor` (~3.6M params, frame-level OT-CFM at 86.13 Hz):**
   - 6-layer hybrid ConvNeXt + RoPE Transformer (`d_model=256`, `n_heads=4`, `ff_mult=3`, AdaLN-Zero timestep + CFG dropout `p_uncond=0.15`).
   - Conditioned on 10 frame-level score features: `phoneme_id` embedding + `[score_midi_norm, note_pos_frac, note_dur_norm, tanh(time_since_onset/0.25), tanh(time_to_offset/0.25), prev_midi_delta_norm, next_midi_delta_norm, is_note_active, phrase_pos_frac]`.
   - Predicts 2 continuous channels:
     - `ch 0`: `f0_residual_st / 2.0` (semitone deviation from MIDI score, clamped `[-2.2, +2.2]` st at inference — captures organic 5–7 Hz vibrato, onset scoops, legato glides, and phrase release!)
     - `ch 1`: `voiced_soft * 2.0 - 1.0` (soft voicedness probability for realistic consonant drops and breathy phrase endings)
   - **Loss:** Masked OT-CFM velocity L1+MSE **plus** `0.15 * Δt` first-order temporal derivative loss on `ch 0` so generated pitch trajectories are silky smooth with zero frame-to-frame jitter.
   - **Training Corpus:** 100% singing — GTSinger real human singing (`EN/IT/DE/ES`, true score MIDI vs. `torchfcpe` F0) + Finnish Stage 5 singing (`1,129` clips).
   - **Inference:** 16 midpoint ODE steps (`cfg_scale = 1.5`, deterministic via `seed`), blended cleanly by the existing `humanize` slider (`0.0` exact MIDI → `0.65` natural pop → `1.0` full expressive ballad).

### Seam D — Local Worker & Engine Integration (`engine/svs_worker.py`, `engine/svs_engine.py`)
- Adds `expression_mode = "flow"` (alongside `"learned"`, `"humanize"`, `"strict"`).
- Default auto-selection when `expression_mode` is omitted: uses `"flow"` if `models/finnish_svs_flow_expr_v2.pt` exists, else `"learned"` if `models/finnish_svs_expr_v1.pt` exists, else `"humanize"`.
- Zero breaking changes to existing `studio.json` files or `FinnishSVSEngine` tests.

---

## 3. Worked Examples (POS & NEG)

### POS-01: English ARPAbet Mapping Masks Foreign Phones Without Polluting Finnish Vowels
- **Input:** English GTSinger word `"the snow"` → `ph = ["DH", "AH0", "S", "N", "OW1"]`, durations `[50ms, 70ms, 160ms, 70ms, 370ms]`.
- **Expected Output:**
  - Mapped IPA: `["<unk>", "<unk>", "s", "n", "o"]`
  - `acoustic_loss_mask`: `0` on `DH`/`AH0` frames, `1` on `s`/`n`/`o` frames.
  - Result: Acoustic model learns real human singing `"s-n-o"` timbre and breathiness without ever associating English schwa `AH0` or `DH` with Finnish tokens.

### POS-02: Italian Geminate & Cardinal Vowel Mapping
- **Input:** Italian GTSinger word `"bella"` aligned by `MMS_FA` (`b, e, l, l, a`).
- **Expected Output:**
  - Mapped IPA: `["b", "e", "lː", "ɑ"]` (adjacent identical Italian `ll` merges into Finnish geminate `lː`!), `acoustic_loss_mask = 1` on all frames.

### POS-03: Beat-Lock Invariant on `FlowDurationPredictor`
- **Input:** MIDI note `[1.000s, 1.500s]` (`500 ms`) with syllable `"kɑn"` (`k` onset, `ɑ` vowel, `n` coda) and predicted log-residuals `[+0.25, -0.10, +0.30]`.
- **Expected Output:**
  - Relative consonant/vowel balance shifts organically (expressive rubato), while the nucleus+coda end stays locked at `1.500s` (`|end - 1.500| < 1e-6`), guaranteeing zero beat drift across a 2-minute arrangement.

### NEG-01: `Paired_Speech_Group` and `Pharyngeal` Exclusion
- **Input:** GTSinger paths `.../let it go/Paired_Speech_Group/0000.wav` and `.../Pharyngeal/song/Pharyngeal_Group/0001.wav`.
- **Expected Output:** Both rejected by `classify_gtsinger_clip()` (`accepted=False`, reason `"paired_speech"` / `"pharyngeal"`).

### NEG-02: Pitch Safety Clamp on `FlowF0ExpressionPredictor`
- **Input:** Extreme random latent or high `cfg_scale=3.0` producing raw residual `+4.1` semitones on a voiced frame and `+0.5` semitones on a `<sil>` frame.
- **Expected Output:** Voiced frame clamped to `+2.2` semitones (`<= 2.2` st max deviation); `<sil>` frame forced to `0.0 Hz` (`unvoiced`).

---

## 4. Verification Plan

1. **Offline Pure-Python / PyTorch Unit Tests (`tests/test_svs_v2.py`):**
   - Verify `POS-01`, `POS-02`, `POS-03`, `NEG-01`, `NEG-02`.
   - Verify `FlowDurationPredictor` + `FlowF0ExpressionPredictor` forward/loss/sample shapes, deterministic seed reproducibility, and `masked_cfm_loss` zero-gradient on `<unk>` masked frames.
2. **Modal Pipeline Gates:**
   - GTSinger pre-cache (`4× L4`) reports exact `pop`/`bel canto` counts, `0` `Paired_Speech_Group` leaks, and `score_midi` coverage.
   - `FlowF0ExpressionPredictor` + `FlowDurationPredictor` training (`1× L4`) verifies smooth vibrato std (`15–45 cents` on sustained notes, NOT flat `0`!) and low note-center pitch bias (`< 15 cents`).
   - `finnish_svs_v2` fine-tune (`1× L40S`, 12k steps) evaluated at `4k`, `8k`, `12k` on the 4 fixed Finnish singing benchmarks (`CER <= 8.5%`, `exact_pitch >= 95%`).
3. **Mandatory Ear-Check:**
   - Render *"Yön Kirkas Kaiku"* locally on Intel Arc XPU with `v2` (`finnish_svs_v2` + `finnish_svs_flow_expr_v2`) against the exact same ACE-Step backing band and A/B against `v1` (`35k` / `40k`) and ACE-Step Stage 5!
