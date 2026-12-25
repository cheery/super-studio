# SPEC-070 — Finnish SVS v3 Continuous Emotional Timbre Control (`Loudness + Effort/Brightness + Breathiness`)

> Status: **Active** (`WRK-013`)
> Seam: `engine/svs_model.py`, `engine/training/gtsinger_prep.py`, `engine/training/modal_svs_v3.py`, `engine/svs_worker.py`, `engine/svs_engine.py`, `engine/runner.py`, `ui/cmd/phrase_voice_score.py`, `ui/gesso/{editors_extra,handlers_editors}.py`

## 1. Problem & Goal

`finnish_svs_v2.pt` conditions frame-by-frame only on IPA phonemes + F0 (with peak-normalized energy), so a singer holds uniform vocal effort across a phrase and cannot continuously morph from whispered breathy intimacy to bright belting/gritty climaxes. In addition, `v2` excluded GTSinger's `Pharyngeal` belting/grit subset.

`SPEC-070` upgrades `FinnishSVSModel` backward-compatibly with zero-initialized residual continuous timbre controls (`loudness`, `effort`, `breathiness`), fine-tunes `finnish_svs_v3.pt` on Modal `L40S` (`~$0.95`) from `finnish_svs_v2.pt` incorporating GTSinger `Pharyngeal` + upweighted `Breathy`, and wires Super Studio voice macros, `curve` automation (`vocal.{loudness,effort,breathiness}`), and `GestureController v1` (`style="vocal"`).

## 2. Model & Physical Mel-Control Extraction (`engine/svs_model.py`)

### 2.1 Zero-Init Residual Timbre Conditioning (100% `v1`/`v2` Compatible)
- `FinnishSVSConfig.use_timbre_controls: bool = False` (default `False` so `finnish_svs_v1.pt` & `finnish_svs_v2.pt` load identically with `strict=True`).
- When `use_timbre_controls=True`:
  - Adds `self.timbre_ctrl_proj = nn.Linear(4, d_model)` initialized to **all zeros**, taking `[effort * has_effort, has_effort, breathiness * has_breathiness, has_breathiness]`.
  - Reuses `energy` + `has_energy` in `self.cont_proj` as **Loudness (`[0, 1]`)**.
  - At step 0 from `finnish_svs_v2.pt`, output is bit-identical to `v2` (zero catastrophic forgetting).

### 2.2 Physical Frame-Level Target Extraction (`extract_mel_timbre_controls`)
Computed directly on the fly from BigVGAN-v2 128-bin Slaney log-mel spectrograms (`0..22050 Hz`, 86.13 Hz frame rate) with 5-frame (~58 ms) temporal smoothing:
- **`loudness` (`[0, 1]`):** Mean log-mel energy across vocal core bins (`1..75`, ~65–4,600 Hz), linearly mapped from `[-9.5, -2.5]` to `[0, 1]` (absolute level, NOT clip-peak-normalized, so quiet whispers stay soft and belts stay loud).
- **`effort` (`[0, 1]` — gain-invariant spectral tilt / Singer's Formant):** `mean(mel[:, 34:80]) - mean(mel[:, 2:24])` (`~1.5–5.2 kHz` vs `~130–1,000 Hz`), mapped from `[-3.2, +0.2]` to `[0, 1]`.
- **`breathiness` (`[0, 1]` — gain-invariant HF aspiration, voiced-only):** `mean(mel[:, 84:118]) - mean(mel[:, 18:54])` (`~5.8–14.5 kHz` vs `~900–2,800 Hz`), mapped from `[-4.2, -0.6]` to `[0, 1]` and multiplied by `uv_mask` (zeroed on unvoiced stops/fricatives so Finnish `s, h, t, k, p` stay crisp).
- **Conditioning Dropout:** 20% independent dropout on each of `loudness`, `effort`, `breathiness` + 15% joint full-drop so inference works smoothly with any subset or `None`.

## 3. Modal Training Pipeline (`engine/training/modal_svs_v3.py`)

1. **`cache_pharyngeal` (2× L4, ~1.5 min, `~$0.03`):** Pre-caches GTSinger `Pharyngeal` (`English`, `German`, `Italian`, `Spanish`) into `/vol/svs_cache/gtsinger_pharyngeal_v3` using exact zero-pollution `FINNISH_IPA_VOCAB` + `loss_mask`.
2. **`train_svs_v3` (1× L40S, 10,000 steps, ~26 min, `~$0.88`):** Warm-starts from `/vol/runs/finnish_svs_v2/best/model.pt` with stratified batches: 42% Finnish singing + 23% GTSinger (`Breathy` 2× upweighted) + 15% GTSinger `Pharyngeal` + 20% Finnish HQ speech. Saves `/vol/runs/finnish_svs_v3/{best,final}/model.pt`.
3. **`eval_v3` (1× L4, ~2 min, `~$0.03`):** Measures Finnish CER + FCPE pitch AND renders 4 expressive Finnish A/B clips (`whisper`, `intimate`, `belt`, and `whisper_to_belt_ramp`) to verify physical loudness, brightness, and breathiness separation.

## 4. Super Studio Integration & UI (Zero `v1` Hash Drift)

- Optional params on `voice.default_params` (omitted when unset): `vocal_loudness`, `vocal_effort`, `vocal_breathiness` (`0..1`), `vocal_gesture` (`bool`).
- Optional `phrase.automations` curves targeting `vocal.loudness`, `vocal.effort`, `vocal.breathiness` evaluated at 86.13 Hz SVS mel rate and passed into `svs_worker.py`.
- `voice.update <vid> vocal_loudness=<0..1|off> vocal_effort=<0..1|off> vocal_breathiness=<0..1|off> vocal_gesture=<true|false>` in `ui/cmd/phrase_voice_score.py`.
- Voice Editor **Vocal Expression (SVS v3)** controls in `ui/gesso/{editors_extra,handlers_editors}.py`.

## 5. Worked Examples (`POS` / `NEG`)

### `POS-01`: Backward-Compatible `v2` Loading & Exact `v3` Zero-Init Identity
- `FinnishSVSModel(FinnishSVSConfig(use_timbre_controls=False))` matches `v2` state dict keys 100%.
- `FinnishSVSModel(FinnishSVSConfig(use_timbre_controls=True))` loads a `v2` checkpoint with `load_state_dict(..., strict=False)` and produces bit-identical output at step 0 (`max_diff < 1e-6`).

### `POS-02`: Trained `finnish_svs_v3.pt` Separates Whisper vs. Belt on Real Finnish Lyrics
- Rendering `"Tähti loistaa pimeässä yössä, sydän kuiskaa nimesi"` in `whisper` (`0.25/0.18/0.88`) vs `belt` (`0.92/0.90/0.10`) produces measurably higher RMS loudness (`>= +3 dB`), higher 1.5–5.2 kHz Singer's Formant brightness, lower voiced breathiness on `belt` vs `whisper`, and clean Finnish intelligibility verified by Whisper CER + ear-check.

### `POS-03`: Super Studio `curve` Automation & Zero `v1` Hash Drift
- Sweeping `vocal.effort` (`0.15 → 0.92`) and `vocal.breathiness` (`0.85 → 0.10`) via `phrase.automations` drives `svs_worker.py` frame-by-frame; clearing voice params restores original `v1` `content_hash`.

### `NEG-01`: Fail-Closed Validation
- Out-of-range `vocal_loudness`, `vocal_effort`, or `vocal_breathiness` (`< 0` or `> 1`) fails `voice.update` cleanly without mutating the graph.
