# SPEC-067 — Audio-to-MIDI Pitch & Onset Tracker (`audio.to_phrase`)

> Status: **Active** (`WRK-071`)
> Seam: `engine/audio_to_midi.py`, `ui/cmd/live_io.py`, `ui/gesso_app.py`, `ui/gesso/editors_extra.py`, `ui/gesso/handlers_editors.py`

## 1. Problem & Goal

Humming, singing, or whistling a melodic hook directly into a microphone (`WRK-054`) is often faster and more natural than clicking notes in a Piano Roll, yet mic takes currently remain opaque `realization` audio clips with no local way to extract an editable, key-snapped canonical `phrase` ready for Piano, Cello, Choir, WASM Synths, or Finnish SVS.

`SPEC-067` adds a fast, deterministic, zero-GPU pure-NumPy Audio-to-MIDI tracker (`engine/audio_to_midi.py`):
1. Exact FFT-accelerated YIN cumulative mean normalized difference (CMND) F0 tracker with pYIN-style multi-candidate median/Viterbi octave-jump suppression (`< 1 s` CPU on 10+ s audio).
2. Combined pitch-change + amplitude/spectral-flux re-attack note segmentation (cleanly separating both melodic steps and repeated same-pitch syllables like `"la-la-la"`).
3. Key-aware scale snapping (`core.procedural.parse_key_signature`), beat quantization, musical velocity estimation, and Undoable `audio.to_phrase` CommandBus verb + Take right-click & Take Inspector actions.

## 2. Algorithm & Contract

### 2.1 Pitch Tracking (`estimate_f0_yin`)
- Mixes input stereo to mono `float64`, removes DC / low-frequency rumble (`~65 Hz` 1-pole HPF), and downsamples to `16 kHz` (if `sample_rate > 16000`).
- Frame window `W = 1024` (~64 ms, covers down to ~60 Hz), hop `H = 256` (`16 ms`).
- Vectorized exact YIN difference function via `np.fft.rfft` across all frames simultaneously:
  $$d_t(\tau) = E_0 + E_\tau - 2 \sum_{j=0}^{W/2-1} x_t[j] \, x_t[j+\tau]$$
  followed by cumulative mean normalization $\mathrm{CMND}(\tau)$ and parabolic sub-sample refinement around the local minimum.
- Voicing gate: frame is voiced when `rms >= max(0.012, 0.04 * global_peak_rms)` and `cmnd_min <= threshold` (`0.18` primary, `0.30` soft fallback when continuing an active pitch).
- **pYIN Octave & Glitch Smoothing**: evaluates primary + harmonic/subharmonic CMND dips and runs a 5-frame voiced median filter to suppress isolated 1–2 frame octave flips without smearing real melodic leaps.

### 2.2 Note Segmentation & Quantization (`transcribe_audio_to_notes`)
- Splits contiguous voiced regions whenever:
  1. Pitch deviates by `>= 0.75` semitones from the current segment's running median for `>= 2` consecutive frames, OR
  2. A strong amplitude/onset re-attack occurs on the same pitch (RMS envelope dips `< 62%` of local peak then rises sharply, separating repeated notes `"G4 - G4"`).
- Drops micro-segments shorter than `min_note_sec` (default `0.075` s).
- Converts each segment's median F0 (`69 + 12 * log2(f0 / 440)`) to integer MIDI pitch `[0..127]`.
- When `snap_key=True` and a valid key signature (e.g. `"C major"`, `"D minor"`) is provided, snaps out-of-scale pitches (`> 0.35` st away from scale tone) to the nearest scale degree in that key (`core.procedural.parse_key_signature`).
- Quantizes `start_beat` and `dur_beats` to `quantize_beats` (default `0.25`, `0` = raw unquantized), prevents overlapping monophonic notes by trimming prior note end to next note start when needed, maps segment RMS to musical MIDI velocity `[52..120]`, and optionally shifts the earliest note to beat `0` when `trim_leading=True`.

### 2.3 CommandBus Verb & UI
- `audio.to_phrase <take_id|wav_path> [name=...] [bpm=...] [key=...] [snap_key=true|false] [quantize=0.25] [min_ms=75] [fmin=75] [fmax=1200] [trim_leading=false] [open=true|false]`
- Right-click context menu on any `realization` node: `"♪ Audio → Phrase (MIDI)"` (runs `audio.to_phrase <nid> open=true`).
- Take Inspector action bar: compact `♪ → Phrase` button.
- Zero `studio.json` schema changes (`v1` golden fixtures 100% untouched).

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Synthetic Hum/Vocal Melody with Vibrato & Repeated Notes (`< 1 s` CPU)
- Given a 4.0 s 48 kHz synthetic vocal melody (`C4, D4, E4, G4, G4, A4, G4` at 120 BPM with `±20 cents` vibrato, harmonics, and light breath noise):
  - `transcribe_audio_to_notes()` runs in `< 1.0 s` CPU and recovers all 7 notes with exact pitches `[60, 62, 64, 67, 67, 69, 67]` and beat alignment within `<= 0.25` beats.

### `POS-02`: Key-Aware Scale Snapping & High-Register Whistling
- A slightly sharp hum (`E4 + 65 cents` = `F4` or `F#4` drift in `C major`) snaps cleanly to the nearest `C major` scale pitch when `snap_key=True`, while `snap_key=False` preserves chromatic pitches.
- A whistled high sine melody (`C5–E5–G5–C6`, `523–1046 Hz`) transcribes accurately with zero octave drops.

### `POS-03`: Real Human Voice Recording + Undo/Redo + Gesso UI
- Running `audio.to_phrase` on a real Finnish human voice recording (`models/voices/fi_soprano_clear.flac` or `henri_vocal.wav`) completes in `< 1.0 s` CPU, extracts clean editable MIDI notes inside human vocal register, persists as an editable `phrase` node with 1-step Undo/Redo, and opens cleanly in the Gesso Phrase Editor.

### `NEG-01`: Fail-Closed Validation
- Silent / unpitched noise take raises a clear `ValueError` (`No pitched notes detected`) without creating an empty phrase.
- Passing a non-realization node (`phrase_piano`) or missing file fails closed.
- Invalid `fmin >= fmax` or negative `quantize` fails closed.
