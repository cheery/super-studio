# SPEC-052: Phrase Front & Back Tails ("Etuhäntä & Takahäntä") for Pickup Drum Fills & Overhangs

- **Status:** Verified (shipped 2026-12-23)
- **Work Card:** `WRK-060`
- **Owner:** Core (`core/kinds.py`) + Engine (`engine/runner.py`) + CommandBus (`ui/cmd/phrase_voice_score.py`) + Gesso UI (`ui/gesso/{audio,phrase_score,handlers_input,variations}.py`)

## 1. Problem & Goal

In real songwriting — especially drum fills, upbeat pickups, and final crash/turnaround overhangs — a 4-bar musical section must anchor its **Bar 1 Beat 1 (`0.0`)** cleanly onto a Track bar boundary (e.g. Bar 5 = beat `16`), while still starting 1–4 beats early (a pickup fill at `beats -2 .. 0`) or extending 1–4 beats past the end of Bar 4 (an overhanging crash/resolution at `beats 16 .. 18`).

Super Studio's `realization` nodes, Track Timeline, Live Audio, and Offline Mix Bounce ALREADY honor `lead_in_sec`, `core_duration_sec`, and `tail_sec`, yet `phrase` nodes had no way to reserve a core region and paint notes into a left Front Tail ("Etuhäntä") or right Back Tail ("Takahäntä").

## 2. Canonical `phrase` Schema (`core/kinds.py`, `G06`-clean)

- Two optional `Decimal` fields on `phrase` payloads (omitted when `0` to guarantee zero `v1` golden-fixture hash drift):
  - `lead_in_beats`: `0 <= v <= 16` (Front Tail / Pickup region `[-lead_in_beats, 0)`).
  - `tail_out_beats`: `0 <= v <= 16` (Back Tail / Overhang region `[core_beats, core_beats + tail_out_beats)`).
- Core Main Region ("Pääalue") remains `[0, length_bars * beats_per_bar)`.
- Note validation allows `Decimal(note.start_beat) >= -Decimal(lead_in_beats)` (when `lead_in_beats == 0`, strictly `>= 0` as before).

## 3. Engine Rendering & Track Alignment (`engine/runner.py`)

In all 3 phrase render paths (`render_realization`, `_recompute_single_stale`, `snapshot_async_recompute`) via a single helper `_prepare_phrase_render_spec()`:
1. `lead_b = float(Decimal(phrase.payload.get("lead_in_beats", "0")))`, `tail_b = float(Decimal(phrase.payload.get("tail_out_beats", "0")))`, `core_b = length_bars * bpb`.
2. When `lead_b > 0` or `tail_b > 0`:
   - Every note in `RenderRequest.phrase_notes` has its `start_beat` shifted by `+lead_b` so all synth/vocal engines receive strictly non-negative render beats `[0 .. lead_b + core_b + tail_b]`.
   - `RenderRequest.length_bars = (lead_b + core_b + tail_b) / bpb`.
3. On the rendered `realization`:
   - `lead_in_sec = engine_lead_in_sec + lead_b * spb`.
   - `core_duration_sec = core_b * spb` (preserving exact core bar duration).
   - `tail_sec = max(0.0, total_audio_dur_sec - lead_in_sec - core_duration_sec)` (automatically spanning `tail_out_beats` plus natural instrument decay).
4. On the Track Timeline, placing the resulting clip at `start_beat = 16` aligns Beat `0` to beat `16`, plays the Front Tail notes during `[16 - lead_b, 16)` in the teal Lead-In wing, and plays Back Tail notes during `[16 + core_b, 16 + core_b + tail_b)` in the amber Tail wing — identically in both live playback and offline mix bounce!

## 4. CommandBus & Piano Roll UX

- `phrase.set_tails <phrase_id> [lead=<beats>] [tail=<beats>] [trim=true|false]` (`ui/cmd/phrase_voice_score.py`):
  - Sets `lead_in_beats` and/or `tail_out_beats` in `[0, 16]` with atomic Undo/Redo.
  - If `trim=false` and any note has `start_beat < -new_lead`, raises `ValueError`; if `trim=true` (used by UI quick buttons), drops notes starting before `-new_lead` in the same Undo step.
- `note.add`, `note.move`, `note.move_many`, `note.paste` allow `beat >= -lead_in_beats`.
- Piano Roll (`ui/gesso/phrase_score.py`, `ui/gesso/audio.py`, `ui/gesso/handlers_input.py`):
  - Translucent teal **Front Tail** shading on `[-lead_in_beats, 0)` with bold teal `B1` boundary line and `-2`, `-1` ruler ticks.
  - Translucent amber **Back Tail** shading on `[core_beats, core_beats + tail_out_beats)` with bold amber `End` boundary line and `+1`, `+2` ruler ticks.
  - Compact 1-click Piano Roll header buttons **`◀L 0b`** (cycles `0 → 1 → 2 → 4 → 0`, auto-scrolling left to reveal the Front Tail) and **`T 0b▶`** (cycles `0 → 1 → 2 → 4 → 0`).
  - Melody playback (`▶ Play`) shifts preview notes by `+lead_in_beats`, plays `[-lead_in_beats .. core_beats + tail_out_beats)`, and draws the live playhead across the full span including negative lead-in beats.

## 5. Worked Examples (`POS` / `NEG`)

- **POS-01 (Schema & Golden Compatibility):** Default phrases omit `lead_in_beats`/`tail_out_beats` (zero hash change); setting `lead=2, tail=2` persists canonical values and accepts notes at `start_beat=-2.0`, `-0.5`, and `16.0`.
- **POS-02 (Render & Track Alignment):** A 4-bar (`16`-beat) drum phrase at 120 BPM with `lead_in_beats=2`, `tail_out_beats=2`, a pickup snare at `beat=-1.0`, kick at `beat=0.0`, and crash at `beat=16.0` renders with `lead_in_sec >= 1.0`, `core_duration_sec == 8.0`, `tail_sec >= 1.0`; placed at `start_beat=16` on a Track, the pickup snare energy lands at `t = 7.5 s` (`beat 15.0`, BEFORE Bar 5!) and Beat 1 kick lands at `t = 8.0 s` (`beat 16.0`) in both offline bounce and live audio!
- **POS-03 (Piano Roll Drawing & Playback):** In Piano Roll with `lead=2, tail=2`, clicking/dragging notes at `beat=-1.5` and `beat=16.5` succeeds cleanly, `pr_left_beat` reaches `-2.0`, and melody preview plays the pickup note before beat 0.
- **POS-04 (`phrase.set_tails` Undo):** Cycling `btn_pr_lead_tail` (`0 → 1 → 2`), adding a pickup note, shrinking with `trim=true`, and running `history.undo` restores both `lead_in_beats` and the pickup note cleanly.
- **NEG-01 (Out-of-range note rejected):** On a phrase with `lead_in_beats=0`, `note.add ... beat=-0.5` raises `ValueError` / `PayloadValidationError`; on `lead_in_beats=2`, `beat=-2.5` is rejected.
- **NEG-02 (`phrase.set_tails` fail-closed when `trim=false`):** Shrinking `lead=0 trim=false` while a note exists at `beat=-1` raises `ValueError` without mutating the phrase.
