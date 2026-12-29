# SPEC-093 — Finnish SVS Zero-Retrain Inference Clarity Upgrades (`WRK-102`)

- **Status:** Verified (shipped)
- **Work Card:** `WRK-102`
- **Owner Seams:** `engine/svs_planner.py`, `engine/svs_engine.py`, `engine/svs_worker.py`, `ui/static/app.js`

## 1. Problem & Goal

`WRK-099`'s 26-clip ear-checked A/B sweep on `finnish_svs_v3` identified four concrete sources of vocal degradation that can be eliminated directly in Super Studio's inference pipeline — with **zero model retraining** and **100% backward compatibility** for explicit user overrides:

1. **Crisp `auto` Default Expression + Safe `flow` Damping:** `expression_mode="auto"` previously selected `finnish_svs_flow_expr_v2` (`flow`), doubling median pitch error (`7.3c → 13.9c`) and causing swoopy onsets on fast or high notes. Defaulting `auto` to `humanize` (`humanize=0.35`, `vibrato_depth_cents=10.0`, `portamento_sec=0.030`) gives consistently crisp, natural Finnish singing while keeping explicit `expression_mode="flow"` / `"learned"` / `"strict"` intact — and damping explicit `flow` residuals on short notes (`< 0.24 s`) + clamping extremes to `±1.25 st`.
2. **Automatic Empty-Tail Trimming & Zero-Noise Padding:** Generating `> 0.55 s` of empty trailing bars inside the DiT extrapolates RoPE and hallucinates `-46 dB` room/breath noise. Synthesizing only up to `min(duration_sec, last_note_end + 0.55)` with a smooth `120 ms` `C¹` raised-cosine release fade and padding exact digital silence (`0.0`) to `duration_sec` drops empty-tail noise to `-inf dB` (`-10+ dB` improvement) and accelerates XPU inference.
3. **Automatic Breath-Gap Chunking for Long Phrases (`> 11.0 s`):** Phrases longer than `11.0 s` extrapolate far past the model's `448`-frame (`5.2 s`) RoPE window. Splitting active synthesis internally at natural rest gaps (`>= 0.22 s`) into `<= 10.5 s` chunks — AFTER full-phrase syllable-to-note pairing so lyrics alignment, word boundaries, and melismas never drift — keeps every chunk inside RoPE's crisp sweet spot and assembles exact full-length stereo audio with `30 ms` `C¹` fades.
4. **Duration-Scaled `word_boundary_clarity` on Fast Notes (`< 0.22 s`):** Carving `70–105 ms` `<sil>` glottal gaps out of short `< 220 ms` notes pushed syllables below the `145 ms` gibberish collapse threshold. Suppressing non-punctuation `<sil>` carving when `min(prev_note_dur, note_dur) < 0.22 s` and preserving `>= max(0.11 s, 0.62 * prev_note_dur)` active vocal floor protects rapid singing while keeping all `SPEC-048` normal-tempo word-boundary clarity intact.

## 2. Contracts & Invariants

### 2.1 Pure-Python Planning Helpers (`engine/svs_planner.py`, zero `torch` import)
- `compute_svs_active_window(notes, duration_sec, *, tail_pad_sec=0.55, min_trim_saving_sec=0.40) -> tuple[float, bool]`:
  - Returns `(active_duration_sec, was_trimmed)`.
  - If `notes` is empty or `duration_sec - (last_note_end + tail_pad_sec) < min_trim_saving_sec`, returns `(duration_sec, False)`.
  - Otherwise returns `(min(duration_sec, last_note_end + tail_pad_sec), True)`.
- `SVSChunkPlan` & `plan_svs_chunks(notes, lyrics_text, active_duration_sec, *, bpm=120.0, max_chunk_sec=10.5, min_chunk_sec=3.5, min_rest_gap_sec=0.22, edge_pad_sec=0.25) -> list[SVSChunkPlan]`:
  - When `active_duration_sec <= max_chunk_sec + 0.5` or `< 2` notes, returns a single chunk covering `[0.0, active_duration_sec]`.
  - Pairs syllables with notes ONCE across the full phrase first, then splits strictly at inter-note rest gaps (preferring widest gap `>= min_rest_gap_sec` inside `[min_chunk_sec, max_chunk_sec]`, falling back to widest gap `>= 0.08 s` if needed; never slicing inside a note or mid-word when a word-boundary gap exists).
  - Each chunk carries `(chunk_index, start_sec, end_sec, notes_local, lyrics_text, fade_in_sec, fade_out_sec)` where `notes_local` are shifted by `-start_sec` and `start_sec..end_sec` stay inside `[0.0, active_duration_sec]`.
- `damp_flow_f0_residual(res_semitones, notes, n_frames, *, hop_sec=SVS_HOP_SEC, fast_sec=0.24, floor_sec=0.14, min_scale=0.25, max_abs_st=1.25) -> np.ndarray`:
  - Pure NumPy helper smoothly attenuating `flow` pitch residuals on fast notes and clamping extreme spikes.
- `plan_phrase_frames(...)` fast-note `word_boundary_clarity` guard:
  - Skips non-punctuation `<sil>` carving when `min(prev_note_dur, note_dur) < 0.22 s`, and requires `prev_note_dur >= 0.22 s` for punctuation pauses.
  - Floors `min_prev_floor` at `max(0.080, 0.62 * prev_note_dur)` for vowels so carved breaks never starve short syllables.

### 2.2 Engine Defaults (`engine/svs_engine.py`)
- `expression_mode` default `"auto"` resolves to `"humanize"` with crisp defaults: `humanize=0.35`, `vibrato_depth_cents=10.0`, `portamento_sec=0.030` (whenever those keys are not explicitly overridden by the user).
- Explicit `expression_mode="flow"` / `"learned"` / `"strict"` continue to work verbatim (including resolving `finnish_svs_flow_expr_v2` / `finnish_svs_expr_v1`).

### 2.3 Worker Synthesis (`engine/svs_worker.py`)
- When `not used_svc`:
  1. Compute `(active_dur, tail_trimmed) = compute_svs_active_window(notes, duration_sec)`.
  2. Plan `chunks = plan_svs_chunks(notes, lyrics, active_dur, bpm=bpm)`.
  3. Synthesize each chunk through the shared warm DiT + BigVGAN-v2 (reusing `ref_mel_t` once!), slicing full-phrase `vocal_curves` / `vocal_gesture` contours to `[ch.start_sec, ch.end_sec]`, applying `damp_flow_f0_residual` when `expression_mode == "flow"`, and overlap-adding with `C¹` raised-cosine fades (`30 ms` internal edges, `120 ms` final trimmed tail fade) onto a clean zero-initialized `duration_sec` output buffer.
  4. Report `active_duration_sec`, `tail_trimmed`, and `num_chunks` in the worker JSON response for full observability.

## 3. Worked Examples (`POS` / `NEG`)

### POS-01: Crisp `auto` Default & Explicit `flow` Override + Damping
- `build_worker_job` with empty `params={}` produces `expression_mode="humanize"`, `humanize=0.35`, `vibrato_depth_cents=10.0`, `portamento_sec=0.030`.
- `build_worker_job` with `params={"expression_mode": "flow"}` resolves `finnish_svs_flow_expr_v2` cleanly; `damp_flow_f0_residual` clamps a `2.5 st` spike to `1.25 st` and scales a `0.15 s` note's residual down by `~0.33×`.

### POS-02: Empty-Tail Trim & Clean Zero-Noise Padding
- A `12.0 s` phrase whose last note ends at `5.0 s` computes `active_dur = 5.55 s` (`was_trimmed=True`). In worker synthesis (and real XPU A/B test), samples past `5.55 s` are exact `0.0` (`-inf dB`, vs `-46 dB` noise before), while total WAV length stays exact `12.0 s`.

### POS-03: Breath-Gap Chunking Preserves Exact Alignment on 20 s Phrase
- A `20.0 s` phrase with 4 clauses separated by `0.5 s` rests splits into 2–3 chunks each `<= 10.5 s` with 100% lossless syllable-to-note pairing (`sum(len(ch.notes_local)) == len(notes)`), zero word splits, and exact full-length assembly.

### POS-04: Fast-Note `word_boundary_clarity` Guard Preserves `SPEC-048`
- Normal `0.5 s` touching notes (`"ja esteet"`) still get the crisp `70–90 ms` `<sil>` glottal onset (`test_wrk050` 100% pass).
- Fast `0.18 s` touching notes (`"ja esteet"`) skip `<sil>` carving so neither syllable drops below `145 ms`.

### NEG-01: Continuous Long Phrase Without Rests & Empty Notes Fail Safely
- `compute_svs_active_window([], 4.0)` returns `(4.0, False)` without crashing.
- A completely unbroken `14.0 s` legato note wall with `0.0 s` gaps falls back cleanly to a single chunk without slicing inside a note or raising.
