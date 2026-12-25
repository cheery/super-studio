# SPEC-071 — Streaming MIDI-to-Score Partituuri Transcriber (`WRK-012`, Inverse of `WRK-011`)

- **Card:** `WRK-012`
- **Status:** In Progress (2026-12-25)
- **Boundary:** Pure stdlib post-processing & Gestate `.notes` serialization (`core/score_transcribe.py` — `G06` clean) + lightweight ~5.8M PyTorch rolling-window neural transcriber (`engine/midi_to_score_model.py`, `engine/midi_to_score.py`, `models/midi_to_score_v1.pt`) + Modal `L4` training pipeline (`engine/training/modal_midi_to_score.py`) + fail-closed `CommandBus` (`midi.to_score`, `midi.rec_start ... quantize=smart`) + Piano Roll / MIDI toolbar **`✦ Smart Score`** button.

## Problem Statement

Playing expressively on a MIDI keyboard without a rigid metronome click (rubato, ritardando, triplets, rolled chords, and two-hand piano playing) breaks standard DAW grid quantization:
- Rigid 1/16th snapping destroys triplets (`1/3`, `2/3`), shifts barlines whenever tempo drifts, and collapses Right-Hand melody + Left-Hand bass into one tangled monophonic/single-staff blob.
- Conversely, disabling quantization (`quantize=off`) leaves raw wall-clock seconds that render as unreadable dotted-64th ties in Sheet Notation and MusicXML/PDF export.

`WRK-012` builds the exact musical inverse of `WRK-011` (`GestureController v1`): a compact streaming neural model (`~5.8M` params, `< 15 ms` CPU inference per 256-note rolling window — zero Intel Arc XPU contention!) trained on real human rubato scores (**ASAP** aligned classical piano performances + **Slakh2100** multi-instrument stems with synthetic continuous rubato/triplet/micro-timing augmentation) that continuously listens to free-time MIDI events and recovers:
1. **Local Beat Duration / Tempo (`log_beat_dur` → BPM & piecewise beat map)** without a metronome.
2. **Quantized Beat Phase & Grid Subdivision** (`12` exact subdivisions per beat = `LCM(4, 3)`, supporting straight 16ths `{0, 0.25, 0.5, 0.75}` AND triplets `{0, 1/3, 2/3}` + `1/6` cleanly without mangling triplets!).
3. **Downbeat Probability (`downbeat_prob`)** & **Phrase Boundary Probability (`phrase_break_prob`)**.
4. **Quantized Score Duration (`11` canonical musical durations)**: `[1/6, 1/4, 1/3, 1/2, 2/3, 3/4, 1.0, 1.5, 2.0, 3.0, 4.0]` beats.
5. **Voice / Hand Separation (`voice_id ∈ {0: Lead/RH, 1: Bass/LH, 2: Inner/Counter}`)**.
6. **Preserved Expressive Micro-Timing (`expr_offset_sec`, optional `tempo_curve`)**: stored cleanly in `phrase.metadata["midi_to_score"]` (and optional extracted `TempoMap` curve) with **zero `v1` golden-fixture schema drift**.

## Architecture & Invariants

1. **Headless Pure Core (`G06` clean):** `core/score_transcribe.py` is 100% pure stdlib and handles:
   - Exact note-feature extraction from raw `(pitch, onset_sec, dur_sec, velocity)` event lists (`extract_note_event_features`).
   - Piecewise-smooth beat-grid integration from predicted per-note `beat_dur_sec`, `subdiv_12`, `downbeat_prob`, and `dur_class` into beat-aligned canonical Super Studio `phrase` note dicts (`reconstruct_score_notes`), preserving per-note `expr_offset_sec` and estimating overall BPM + `TempoMap` knots.
   - Heuristic zero-checkpoint fallback (`heuristic_predict_note_score`) using IOI autocorrelation tempo tracking + 12-subdiv snapping + pitch/continuity RH/LH voice separation so tests & checkpoint-free machines work identically offline.
   - Clean Gestate `.notes` serialization (`format_gestate_notes`).
2. **Compact Rolling-Window Neural Model (`engine/midi_to_score_model.py`):**
   - Input per note (`D_in = 14`): `[pitch_norm, pitch_pc_sin, pitch_pc_cos, vel_norm, log_dur_sec, log_ioi_prev, log_ioi_next, is_chord_prev, is_chord_next, chord_rank_norm, dpitch_prev, dpitch_next, local_density, rel_pitch_window]`.
   - Backbone: `d_model=256`, `n_layers=8`, `n_heads=8`, SwiGLU FFN (`ffn_mult=2.5`), RoPE self-attention with causal/rolling-window masking (`window_size=256`, `lookahead=8` notes = ~0.5–1.5 s musical lookahead for streaming accuracy!). Total `~5.8M` params (`~11.6 MB` fp16).
   - Multi-task heads:
     - `beat_dur_head` → `log(beat_dur_sec)` (Huber loss; `BPM = 60 / exp(y)`).
     - `subdiv_head` → 12-class logits (`0..11` in 1/12 beat units = straight 16ths + triplets!).
     - `dur_head` → 11-class logits (canonical score note values).
     - `voice_head` → 3-class logits (`0=RH/Lead, 1=LH/Bass, 2=Inner`).
     - `downbeat_head` → binary logit (`1` on bar downbeat).
     - `phrase_break_head` → binary logit (`1` at phrase boundary).
3. **Streaming & Offline Engine (`engine/midi_to_score.py`):**
   - `StreamingMidiToScoreSession`: accepts live `feed_note_on(pitch, velocity, t_sec)` / `feed_note_off(pitch, t_sec)` events, runs rolling-window inference (`< 15 ms` CPU) on finalized notes, exposes live `snapshot()` (`estimated_bpm`, `beat_count`, `voices`, `phrases`), and commits cleanly on `finish()`.
   - `transcribe_midi_events(...)` & `transcribe_midi_file(...)`: batch/offline entry points automatically loading `models/midi_to_score_v1.pt` when present (falling back cleanly to heuristic mode when absent).
4. **Super Studio Integration (`ui/cmd/live_io.py`, `ui/gesso/midi_mic.py`, `ui/gesso/phrase_score.py`):**
   - `midi.to_score <phrase_id|mid_path> [split_voices=true|false] [split_phrases=false|true] [name=<str>] [export_notes=<path>]`: transcribes a rubato/unquantized `phrase` (converting existing beat timestamps via current project BPM to wall-clock seconds) or `.mid` file into clean quantized `phrase` node(s) in **1 single Undo step**, storing preserved expressive timing offsets & estimated BPM in `metadata["midi_to_score"]`.
   - `midi.rec_start [phrase=<id>] quantize=smart [mode=overdub|replace]`: records free-time rubato MIDI without fighting a metronome grid and runs `MidiToScoreTranscriber` on `midi.rec_stop`!
   - Phrase Editor MIDI toolbar **`✦ Smart`** toggle/action (`btn_midi_smart_score`) to 1-click transcribe the active unquantized phrase (or record in `quantize=smart` mode).

## Worked Examples (`POS` / `NEG`)

### `POS-01`: Free-Time Rubato Triplet Melody + Bass Separation (Streaming + Batch)
- **Input:** 2-hand MIDI performance played with continuous rubato (`110 BPM → 92 BPM → 120 BPM`, no metronome): RH plays a C-major triplet melody (`C5–D5–E5` in 1 beat = `1/3` beat each + `G5` half note), LH plays steady quarter-note bass (`C3–G2–A2–F2`) with `±20 ms` human jitter.
- **Expected:**
  - `StreamingMidiToScoreSession` recovers local BPM within `±8%`, preserves triplet subdivisions (`0.0, 0.3333, 0.6667` beats — NOT mangled into `0.0, 0.25, 0.5, 0.75`!), separates RH (`voice=0`) vs LH (`voice=1`) with `>= 95%` accuracy, outputs valid Super Studio `phrase` note dicts (`dur_beats` quantized to canonical values) + preserved `expr_offset_sec` metadata, and exports valid Gestate `.notes` text.

### `POS-02`: `midi.to_score` CommandBus Atomic Undo & Zero `v1` Drift
- **Input:** `midi.to_score phrase_0001 split_voices=true` on a rubato 2-hand phrase.
- **Expected:** Creates clean RH + LH `phrase` nodes (with `metadata["midi_to_score"]`), single `undo` removes all created nodes atomically, and standard `phrase` nodes without `midi.to_score` have 0 hash drift.

### `NEG-01`: Fail-Closed Invalid Inputs
- **Input:** `midi.to_score nonexistent_id`, `midi.to_score /tmp/does_not_exist.mid`, or empty phrase (0 notes).
- **Expected:** Raises/returns `ok=False` with clear error message without mutating graph or leaving orphan nodes.
