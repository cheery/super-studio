# Spec 012: Neural Expressive Gesture Controller (`WRK-011`)

**Status:** Verified (shipped)

> **Status:** Draft for approval (`2026-12-20`).
> **Goal:** Distill real human musical phrasing (bow swells, delayed vibrato, portamento glides, blues micro-bends, breath pauses, spectral brightness bloom, rosin/breath noise, and onset micro-timing) into a **universal, synth-agnostic 6-channel 100 Hz continuous performance signal (`super-studio-gesture/v1`)** generated from rigid MIDI notes by a compact **`~6.4M` OT-CFM `GestureFlowModel`**.

---

## 1. Design Philosophy: Format First, Synth-Agnostic

Any expressive synthesizer — `gestate`, modular CV, WebAudio, SuperCollider, Csound, MPE synths, or Super Studio's own `curve` automation nodes — needs the same fundamental physical performance controls. Instead of coupling the neural model to one language's DSL, the model predicts **six universal physical continuous signals at 100 Hz (`10 ms` frame hop)**, and lightweight adapters serialize them to:

1. **`.gesture.json`** — Canonical self-describing JSON (`super-studio-gesture/v1`, ~35 KB per 8s phrase).
2. **`.gesture.csv`** — Plain tabular columns (`t_sec,f0_hz,pitch_dev_cents,amplitude,brightness,noisiness,onset_impulse,voicing`) readable by any script, spreadsheet, Rust/C host, or audio engine.
3. **`.gesture.wav`** — 6-channel IEEE `FLOAT` DC-coupled CV audio (100 Hz or linearly upsampled to 48 kHz for direct DAW/Eurorack/plugin routing).
4. **`.gesture.npz`** — Compact NumPy binary bundle for batch Python/DSP pipelines.
5. **`.gesture.ges` (optional thin Gestate adapter)** — Simplifies each 100 Hz curve via Douglas-Peucker into Gestate's native `List Envelope` (`[Step t0 v0, Ramp t1 v1, ...]`) so any `.ges` instrument (`violin.ges`, `blues.ges`, etc.) can `include` or paste it directly with zero engine changes.

---

## 2. Canonical 6-Channel Continuous Control Schema (`100 Hz`)

Every channel is defined at uniform frame timestamps $t_k = k / 100.0\text{ s}$ ($k = 0 \dots T-1$):

| Index | Channel Name | Physical Unit | Canonical Range | Model Target Transform | Musical Meaning |
|---:|---|---|---|---|---|
| `0` | `pitch_dev_cents` | cents | `[-200.0, +200.0]` | `clip(cents, -200, 200) / 100.0` (in `[-2, +2]`) | Vibrato (rate/depth/delay), portamento slides, pitch scoops, blues bends (`0` = exact MIDI pitch) |
| `1` | `amplitude` | norm | `[0.0, 1.0]` | `sqrt(amp)` or linear `[0, 1]` → stored in `[0, 1]`, trained in `[-1, +1]` via `2*x - 1` | Perceptual bow/breath pressure envelope (*messa di voce*, legato dips, staccato decay, accents) |
| `2` | `brightness` | norm | `[0.0, 1.0]` | `2*x - 1` | Normalized spectral centroid relative to F0 (filter cutoff openness, sul ponticello vs. sul tasto, horn lip bloom) |
| `3` | `noisiness` | norm | `[0.0, 1.0]` | `2*x - 1` | Aperiodicity / breathiness / bow-rosin scratch / pick transient noise (`0` = pure harmonic, `1` = airy/noisy) |
| `4` | `onset_impulse` | norm | `[0.0, 1.0]` | `2*x - 1` | Re-articulation / attack transient impulse (`~0.1` soft legato slur, `~0.9` sharp marcato/pluck, encodes human micro-timing offset) |
| `5` | `voicing` | prob | `[0.0, 1.0]` | `2*x - 1` | Continuous sounding gate / phonation probability (`0` = breath pause / lifted bow, `1` = actively sounding) |

Derived convenience curves exported alongside the 6 channels:
- `nominal_midi[t]`: nearest/active score MIDI pitch (piecewise constant, `0.0` in rests before first note, held across short gaps for smooth portamento reference).
- `f0_hz[t] = 440.0 * 2.0 ** ((nominal_midi[t] + pitch_dev_cents[t] / 100.0 - 69.0) / 12.0)` (zeroed when `voicing[t] < 0.05` if requested, or continuous for oscillator phase stability!). **Decision:** Keep `f0_hz[t]` **continuous** even during rests (holding the previous/upcoming pitch smoothly) so oscillators never glitch/click to 0 Hz when gated by `amplitude`!

---

## 3. Conditioning Inputs (`[T, 12]` Score Features + `style_id` + `intensity`)

### Instrument / Performance Styles (`GESTURE_STYLES`, 6 classes)
| `style_id` | Name | Training Sources on `daw-instrument-vol` | Signature Gestures |
|---:|---|---|---|
| `0` | `vocal` | `/vol/gtsinger` (1,770 real 48 kHz dry studio singing clips, EN/IT/DE/ES, pop + bel canto) | Delayed vibrato, breathy onsets, vocal scoops, phrase breathing |
| `1` | `bowed_strings` | `/vol/urmp` (`vn`, `va`, `vc`, `db`) + monophonic Slakh strings | Bow swells (*messa di voce*), portamento glides, rosin scratch, rich vibrato |
| `2` | `woodwind` | `/vol/urmp` (`fl`, `ob`, `cl`, `bn`, `sax`) + monophonic Slakh reeds | Breath phrasing, airy attack noise, soft tonguing, gentle vibrato |
| `3` | `brass` | `/vol/urmp` (`tpt`, `hn`, `tbn`, `tba`) + monophonic Slakh brass | Brightness bloom with amplitude, crisp brassy attack, warm lip vibrato |
| `4` | `plucked_guitar` | Monophonic melodic `/vol/slakh2100/train` guitar & bass stems | Crisp `onset_impulse`, exponential brightness/amplitude decay, blues string bends |
| `5` | `keyboard_synth` | Monophonic melodic `/vol/slakh2100/train` synth lead / piano / organ melodies | Smooth legato velocity shaping, expressive filter sweeps, subtle pitch inflection |

### Per-Frame Score Conditioning Vector (`[T, 12]` at 100 Hz)
For each 10 ms frame $t$:
1. `active_mask` (`0` or `1`)
2. `midi_norm` (`(midi - 60.0) / 24.0`, held smoothly across brief rests so portamento knows departure/arrival pitch)
3. `velocity` (`0..1`, nominal score velocity)
4. `note_rel_pos` (`0..1` progress within current note, `0` in rests)
5. `note_log_dur` (`log1p(note_dur_sec)` clipped to `[0, 3]`)
6. `dist_from_onset` (`exp(-dt_since_onset / 0.15)` — sharp onset cue)
7. `dist_to_offset` (`exp(-dt_until_offset / 0.15)` — release/anticipation cue)
8. `prev_interval_norm` (`clip((curr_midi - prev_midi) / 12.0, -2, 2)` — informs upward/downward portamento & scoop direction!)
9. `next_interval_norm` (`clip((next_midi - curr_midi) / 12.0, -2, 2)` — informs anticipatory glide & breath!)
10. `prev_gap_norm` (`clip(gap_before_note_sec, 0, 2) / 2.0` — `0` for legato, `> 0.15` for breath/re-bow!)
11. `next_gap_norm` (`clip(gap_after_note_sec, 0, 2) / 2.0` — informs release length vs. legato bridge!)
12. `phrase_pos` (`t / max(duration_sec, 0.1)` in `[0, 1]` — global phrase arc!)

Plus scalar global conditioning:
- `style_id` (`0..5`, embedded into `d_model`)
- `intensity` (`0..1`, mean phrase dynamic energy during training, user-controllable macro knob at inference — e.g. `0.25` intimate/delicate vs `0.85` passionate/dramatic!)
- `expression_strength` (post-generation or CFG scale multiplier, default `1.0`, `cfg_scale = 1.8`, `steps = 12` midpoint ODE!)

---

## 4. Model Architecture (`GestureFlowModel`, ~5.75M Params)

Optimal-Transport Conditional Flow Matching (OT-CFM) over target curves $x_1 \in \mathbb{R}^{B \times T \times 6}$:
- **Interpolation:** $x_t = (1 - t) x_0 + t x_1$, $x_0 \sim \mathcal{N}(0, I)$, target velocity $v^* = x_1 - x_0$.
- **Backbone (`d_model = 192`, `n_layers = 8`, `n_heads = 4`, `ffn_mult = 2.5`):**
  - Input projection: `Linear(6 + 12, 192)` + `SinusoidalTimeEmbedding(t)` + `Embedding(style_id)` + `Linear(1, 192)(intensity)` fused via **bottlenecked AdaLN-Zero** (`192 → 96 → 1152`).
  - 8 hybrid **ConvNeXt (kernel=7) + RoPE Self-Attention + SwiGLU** blocks (identical proven recipe to `FlowF0ExpressionPredictor` in `engine/svs_flow_expression.py` — local kernel=7 captures sharp attacks & 5–7 Hz vibrato cycles while RoPE self-attention captures phrase-wide crescendos and breath arcs!).
  - Output head: `RMSNorm -> Linear(192, 6)`.
- **Loss weighting:**
  - `pitch_dev_cents` loss weighted by `active_mask * voicing_gt` (so silence never corrupts pitch deviation) + `0.15 * inactive` anchor toward `0` (so pitch stays clean during rests).
  - Channels `1..5` (`amplitude, brightness, noisiness, onset_impulse, voicing`) trained across **all frames** (including rests, pre-roll breaths, and release tails!) with Huber/MSE velocity loss + `0.15` first-order temporal derivative loss (`diff(v_pred) - diff(v_true)`) for ultra-smooth, click-free control curves!
- **Classifier-Free Guidance (CFG):** 10% dropout of `(style_id, intensity)` during training; `cfg_scale = 1.8` at inference.
- **Speed & Footprint (measured):** **`5,752,710` params** (`~11.5 MB` bf16 / `~23 MB` fp32), **`~238 ms`** on local Intel Arc XPU (`~2.5 s` on pure CPU) for a full 10-second phrase (`T = 1000` frames, 12 midpoint CFG steps)!

---

## 5. Worked Examples (POS & NEG)

### Example 1 (POS): Legato Bowed Violin Phrase (`style="bowed_strings"`, 4.0 s, 4 notes)
- Input notes: `A4 (69, 0.0..1.0s)`, `C#5 (73, 1.0..2.0s)`, `E5 (76, 2.0..3.5s)`, rest `3.5..4.0s`.
- Expected output properties (`T = 400` frames at `100 Hz`):
  - `f0_hz` stays continuous & positive across all 400 frames (never drops to 0 Hz in the rest).
  - `amplitude` swells smoothly on the long `1.5s` `E5` note and decays cleanly to `< 0.05` in the `3.5..4.0s` rest.
  - `pitch_dev_cents` stays bounded in `[-200, +200]`, exhibits smooth glide around `t=1.0s` (`+4` semitone upward interval) and `5–7 Hz` vibrato on the sustained `E5`.
  - `.gesture.json` validates against `format == "super-studio-gesture/v1"`, `.gesture.csv` has exact 400 data rows + header, `.gesture.wav` has shape `(400, 6)` float32, and `.gesture.ges` produces valid Gestate `List Envelope` syntax (`[Step ..., Ramp ...]`).

### Example 2 (NEG): Empty Score or Out-of-Bounds Clamping
- Empty notes `[]` over `2.0 s`: rasterizer produces valid all-zero `active_mask` (`T = 200`, finite features, no division-by-zero / NaN), `voicing` & `amplitude` stay near `0`, `f0_hz` defaults cleanly to `A4 = 440.0 Hz` without NaN.
- Unknown `style="kazoo"`: raises explicit `ValueError` listing the 6 valid styles (never silently corrupts embedding index).
- Out-of-range raw pitch deviation during training extraction (e.g. octave tracking jump `+1200 cents` on unvoiced transient): masked out (`voicing_gt = 0`) and hard-clipped to `[-200, +200]` cents before normalization so outliers never destabilize flow matching.

---

## 6. Verification & Cost Plan

1. **Offline tests (`tests/test_gesture_controller.py`, `< 1 s` CPU):**
   - Score rasterizer (`[T, 12]` shape, intervals, gaps, empty score safety).
   - Physical 6-channel audio feature extractor on synthetic test tones (verifies exact vibrato cents recovery, amplitude swell tracking, bright saw vs. dark sine brightness separation, white-noise vs. pure-sine noisiness separation, and transient onset impulse peak).
   - `GestureFlowModel` forward loss, finite gradients, 12-step CFG sampling bounds, and deterministic seed reproducibility.
   - All 5 export formats (`.gesture.json`, `.gesture.csv`, `.gesture.wav`, `.gesture.npz`, and Gestate `List Envelope` Douglas-Peucker `.ges` snippet).
2. **Modal.com Training (`engine/training/modal_gesture_train.py`, requires human go-ahead per `CHARTER.md` §4):**
   - Cache extraction on `L4` (`~10–15 min ≈ $0.15–$0.20`): URMP (all 44 chamber pieces, ~140 real human solo tracks) + GTSinger (1,770 dry 48 kHz real studio singing clips) + Slakh2100 monophonic melodic stems (guitar/bass/synth/brass/reeds).
   - Training `~6.4M` `GestureFlowModel` on `L4` (`20,000` steps, batch 64, `~15–20 min ≈ $0.25`): total **`~$0.45`**.
3. **Ear-Check Verification:**
   - Drive `~/gestate/examples/audio/violin.ges`'s own violin synth with our trained `GestureFlowModel` vs. Gestate's static `sine 5.5` + `adsr` baseline and render A/B WAVs via `python -m gestate.audioperform`!
