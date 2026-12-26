# SPEC-078: MIDI Jam Auto-Split on Pause (`WRK-080`)

## 1. Goal

Let a musician type a phrase base name (e.g. `Fraasi` or `Motif`) in the **`▦ MIDI`** modal (or CLI `midi.rec_start`), play calmly on a MIDI keyboard with natural pauses between ideas, and automatically slice the recording at pause gaps into clean, beat-0-normalized, numbered canonical `phrase` nodes (`Fraasi 1`, `Fraasi 2`, `Fraasi 3`, ...) committed in **one atomic Undo step**.

## 2. Pure-Stdlib Core Contract (`core/midi_jam.py`, `G06` clean)

1. **`split_notes_on_pauses(notes, *, pause_beats, time_sig="4/4", quantize_beats=None, cc_streams=None) -> list[JamPhraseSegment]`**
   - Sorts input notes by `(start_beat, pitch)`.
   - Tracks polyphonic `running_end = max(running_end, start_beat + dur_beats)` so sustained chords or overlapping left/right-hand notes **never** split mid-chord.
   - Starts a new segment whenever `next_note.start_beat - running_end >= pause_beats`.
   - For each segment:
     - Computes `origin_beat = min(start_beat)` and shifts every note by `-origin_beat` so each resulting phrase starts cleanly at beat `0`.
     - If `quantize_beats` is set (`> 0`), re-quantizes shifted note onsets/durations onto the beat-0 grid (preserving `>= quantize_beats` duration).
     - Computes `length_bars = max(1, ceil(max_end_beat / beats_per_bar(time_sig)))`.
     - Slices any matching `cc_streams` samples within `[origin_beat - 0.5, seg_end + 0.5]`, shifts their beat coordinates by `-origin_beat` (clamped `>= 0`), and simplifies via `core/midi_cc.py::simplify_cc_points()`.
2. **`allocate_numbered_phrase_names(base_name, count, existing_names) -> list[str]`**
   - Trims `base_name` (defaults to `"Idea"` if blank after strip).
   - Scans `existing_names` (case-insensitive) for existing `"<base> <N>"` entries and allocates `count` strictly non-colliding sequential names starting at `max_existing + 1` (e.g. if `Fraasi 1` and `Fraasi 2` already exist, yields `Fraasi 3`, `Fraasi 4`, ...).
3. **`count_live_jam_segments(completed_notes, *, has_held_notes, cur_beat, pause_beats) -> int`**
   - Pure helper for live HUD feedback during recording (`1`, `2`, `3`, ... clips detected so far).

## 3. CommandBus Contract (`ui/cmd/live_io.py`)

- **`midi.rec_start [phrase=<id>] [quantize=smart|off|snap|<beats>] [mode=overdub|replace] [split_name=<str>] [pause_sec=2.0]`**
  - When `split_name` is omitted/empty: unchanged single-phrase recording behavior.
  - When `split_name` is non-empty:
    - Validates `0.3 <= pause_sec <= 30.0` (fail-closed `ValueError` outside range).
    - Does **not** require an editable currently focused phrase (creates fresh editable `phrase` nodes on Stop).
    - Arms free-play Jam mode: waits silently for first note-on (no looping turnaround click), captures all notes + phrase CC samples continuously with zero audio jitter.
- **`midi.rec_stop`**
  - When stopping a Split Jam session:
    - If `0` notes captured: creates `0` phrases, no graph mutation, clean status message.
    - Otherwise splits on `pause_beats = pause_sec * bpm / 60.0`, optionally runs `transcribe_phrase_notes(..., split_voices=False)` per segment when `quantize=smart`, optionally applies `Vel→Vol` Note Shells when enabled, creates all numbered `phrase` (and per-phrase `curve`) nodes in **1 atomic Undo step**, focuses the first created phrase, persists `studio.json`, and returns `created_phrase_ids`, `created_names`, `recorded_count`, `curves_created`.

## 4. Gesso UI Contract (`ui/gesso/midi_mic.py`, uniform `layer=10`, `<= 2000 L`)

- Inside `_render_midi_modal`:
  - Compact **`Split`** row (`layer=10`) with:
    - `midi_split_name_in` text input (`placeholder="Base name (e.g. Fraasi) — empty = single phrase"`)
    - `btn_midi_split_clear` (`×`, shown when non-empty)
    - `midi_split_gap_sel` pause-gap dropdown (`1.5s`, `2.0s`, `3.0s`, `4.0s`, `6.0s`)
  - Record button (`btn_midi_rec_toggle`) switches cleanly to **`● Jam Split`** when a split name is entered and **`■ Stop (N·Mn)`** while recording, showing live clip count & note count.

## 5. Worked Examples (`POS` / `NEG`)

- **POS-01 (Calm 3-Idea Keyboard Jam → `"Fraasi 1"`, `"Fraasi 2"`, `"Fraasi 3"`):** At 120 BPM with `split_name="Fraasi"` and `pause_sec=2.0` (`4.0` beats), user plays a C-major motif at `b=0..2`, pauses until `b=8`, plays an A-minor chord+melody at `b=8..11`, pauses until `b=17`, and plays a final 2-bar riff at `b=17..22`, then runs `midi.rec_stop`. Exactly 3 editable phrases (`Fraasi 1`, `Fraasi 2`, `Fraasi 3`) are created in **1 atomic Undo step**, each starting cleanly at beat `0.0` with tight `length_bars` (`1`, `1`, `2`), and `undo` removes all 3 at once.
- **POS-02 (Continuation Numbering Without Collisions):** Running a second Jam session with `split_name="Fraasi"` after `Fraasi 1..3` already exist creates `Fraasi 4` and `Fraasi 5` without overwriting or duplicating names.
- **POS-03 (Polyphonic Held Chord Never Splits Early + Per-Segment CC Curves):** Holding a bass note from `b=0..6` while playing right-hand notes at `b=0` and `b=5` stays inside **1** phrase (because `5.0 < running_end=6.0`), while Mod Wheel sweeps during segment 1 (`b=0..3`) and segment 2 (`b=12..15`) attach separately to `Fraasi 1` and `Fraasi 2` shifted to beat `0`.
- **NEG-01 (Invalid `pause_sec` Fails Closed):** Calling `midi.rec_start split_name=Fraasi pause_sec=0.05` or `pause_sec=99` raises `ValueError` without arming a recording session.
- **NEG-02 (Empty Split Jam Makes Zero Graph Changes):** Starting `midi.rec_start split_name=Fraasi` and stopping immediately with 0 notes creates 0 phrases and pushes 0 Undo snapshots.
- **NEG-03 (Gesso `layer=10` Invariant):** Every new widget (`midi_split_name_in`, `midi_split_gap_sel`, `btn_midi_split_clear`) inside `_render_midi_modal` stays strictly at `layer=10` (`BUG-064`).
