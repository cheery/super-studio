# SPEC-051: Anti-Loop Creative Variation Flow (`✦ Fork Var`, Repeat Badges, `→ Continue` Ghost Notes, Track `✂ Split` & `ƒ Quick Var`)

- **Status:** Verified (shipped 2026-12-23)
- **Work Card:** `WRK-059`
- **Owner:** Core (`core/arrange.py`) + CommandBus (`ui/cmd/track_mixer.py`) + Gesso UI (`ui/gesso/{variations,track_mixer,phrase_score,handlers_input}.py`, `ui/gesso_app.py`)

## 1. Problem & Goal

On the Track Timeline, cloning an identical audio clip (`Ctrl+D` / Outliner `+`) takes 1 gesture, whereas creating a musical variation, writing a fresh answering phrase, or carving a subtractive 2-beat break takes 7 steps across 3 views. This friction asymmetry nudges composers toward static copy-paste loops.

`SPEC-051` eliminates that asymmetry by making **variation, continuation, and subtractive carving** 1-click operations that preserve full DAG provenance and atomic Undo/Redo.

## 2. Pure Core Contracts (`core/arrange.py`, `G06`-clean)

1. `compute_clip_repeat_counts(clips: Sequence[Mapping[str, Any]]) -> dict[str, int]`
   - Groups clips by `(lane_id, source_node_id)` sorted by `(start_beat, clip_id)`.
   - Returns `{clip_id: occurrence_index}` (1-based). Only `occurrence_index >= 2` renders a `×2`, `×3`, … repeat-honesty badge on the Track Timeline.
2. `split_track_clip_payload(track_payload, clip_id, *, split_beat, bpm, source_duration_sec) -> tuple[dict, str, str]`
   - Splits `clip_id` at `split_beat` (strictly inside `(start_beat, end_beat)` with `>= 0.125` beat margin on both sides).
   - Left clip keeps `clip_id` and sets `trim_end_sec = trim_start_sec + left_sec`.
   - Right clip gets a fresh unique `clip_id`, `start_beat = split_beat`, `trim_start_sec = trim_start_sec + left_sec`, preserving `orig_trim_end_sec` if set, plus `lane_id`, `channel`, `gain_db`, `label`.
   - Raises `ValueError` if `clip_id` is missing or `split_beat` is outside the clip's split-able span.
3. `thin_phrase_notes(notes: Sequence[Mapping[str, Any]], *, keep_ratio: float = 0.5) -> list[dict[str, Any]]`
   - Subtractive B-section helper: deterministically thins dense phrases by prioritizing bar downbeats and strong beats (`beat % 1 == 0`, then `beat % 0.5 == 0`, preserving lowest/highest anchor notes on chords) while always retaining at least 1 note if input is non-empty.

## 3. CommandBus Verbs (`ui/cmd/track_mixer.py`)

1. `track.fork_clip <track_id> <clip_id> [place=replace|after] [open=true]`
   - Resolves `clip_id`'s upstream `realization` → `(phrase, voice, seed, engine_id, bpm, key)`.
   - Rejects non-realization / non-phrase-derived clips (e.g. nested tracks or raw mic takes) cleanly with an actionable error.
   - Creates an editable forked `phrase` (`"<orig> (var N)"`) preserving `notes`, `length_bars`, `time_sig`, `rhythm_grid`, `lyrics_text`, `language`, and `mask_phrase_id`, and sets `metadata["prev_phrase_id"] = orig_phrase.id`.
   - Creates a linked derived `realization` via `runner.prepare_realization_placeholder(..., seed=fresh_seed)` whose initial `audio_sha256` / `duration_sec` clones the original take's audio (with `pending=False`) so playback works immediately until edited, while editing any note immediately marks it stale and `✦ Render` / `↻ Resync` recomputes that exact node in-place!
   - If `place=replace`: updates `clip_id`'s `source_node_id` / `realization_id` / `label` in-place on `track_id`.
   - If `place=after`: inserts a new clip on the same `lane_id` / `channel` at `start_beat + core_beats`.
   - When `open=true`, focuses the forked `phrase` in the Phrase Editor with `selected_voice_id = voice_id` and `selected_realization_id = new_real_id`.
2. `track.continue_clip <track_id> <clip_id> [bars=<same>] [open=true]`
   - Creates a fresh **blank** editable `phrase` (`"<orig> (cont N)"`) inheriting `length_bars`, `time_sig`, `language`, and `mask_phrase_id`, with `metadata["prev_phrase_id"] = orig_phrase.id` so the Piano Roll displays the previous phrase's final bar as translucent ghost notes.
   - Creates a `pending=True` placeholder `realization` (for instrumental voices; for vocal voices without lyrics yet, links cleanly once lyrics are entered or focuses the phrase with voice pre-selected), places it immediately after `clip_id` on the same lane when created, and opens the new phrase in the Phrase Editor.
3. `phrase.continue <phrase_id> [bars=<same>] [open=true]`
   - Same blank continuation phrase workflow directly from the Phrase Editor (`→ Cont`), preserving `time_sig`, `mask_phrase_id`, and `metadata["prev_phrase_id"]`.
4. `track.split_clip <track_id> <clip_id> [beat=<auto>]`
   - Uses `split_track_clip_payload()` to split the clip cleanly at `beat` (or clip midpoint if omitted) in 1 atomic Undo step.
5. `track.quick_var_clip <track_id> <clip_id> mode=<oct_up|oct_down|thin>`
   - Creates a derived or forked quick variation of the clip's upstream phrase (`+12st`, `−12st`, or `thin_phrase_notes(..., keep_ratio=0.5)`), renders it with the clip's exact `voice` (sync or async queue), and swaps it into `clip_id` in-place!

## 4. Gesso UI Surfaces

- **Track Clip Repeat Honesty Badges (`ui/gesso/track_mixer.py`):** Clips with `repeat_count >= 2` on the same lane render a crisp compact amber pill (`×2`, `×3`, …) at the top-right corner of the clip core body (when `cw_core >= 54 px`).
- **Track Selection Action Bar (`ui/gesso/track_mixer.py` / `ui/gesso/variations.py`):** When an editable clip is selected, surfaces compact 1-click buttons right alongside `Copy / Paste / Dup`: `✦ Fork` (in-place variation), `→ Cont` (new blank continuation after), and `✂ Split` (split at playhead or midpoint). Hotkeys: `Ctrl+Shift+D` = Fork Variation After, `S` = Split Selected Clip.
- **Track Clip Right-Click Context Menu (`ui/gesso/variations.py` / `ui/gesso_app.py`):** When right-clicking a Track clip, prepends clip-scoped actions: `✦ Fork Variation (In-Place)`, `✦ Fork Variation After (Ctrl+Shift+D)`, `→ Continue New Phrase After`, `✂ Split Clip Here (S)`, `ƒ Quick Var: +1 Oct`, `ƒ Quick Var: −1 Oct`, `ƒ Quick Var: Thin 50%`.
- **Piano Roll Previous-Bar Ghost Notes (`ui/gesso/phrase_score.py`):** When the active phrase has `metadata["prev_phrase_id"]` pointing to an existing phrase, draws translucent violet ghost reference notes (from the previous phrase's final bar mapped into Bar 1, with a subtle `← Prev: <name>` pill in the Piano Roll header) plus a compact `→ Cont` button to keep writing forward without leaving flow!

## 5. Worked Examples (`POS` / `NEG`)

- **POS-01 (`track.fork_clip` replace & after):** Clip `c1` (`phrase_a × voice_a`) repeated as `c2` (`×2`). Running `track.fork_clip track_song c2 place=replace` creates editable `phrase_a_var` (`metadata.prev_phrase_id == phrase_a`), points `c2` to new derived `realization_var`, keeps `c1` untouched on `phrase_a`, and editing a note in `phrase_a_var` marks ONLY `realization_var` stale (not `c1`!).
- **POS-02 (`compute_clip_repeat_counts`):** 3 clips of `r1` on `lane_1` at beats `0, 16, 32` plus 1 clip of `r2` at beat `48` yield `{c1: 1, c2: 2, c3: 3, c4: 1}`.
- **POS-03 (`track.split_clip`):** Splitting a 4-bar (`16`-beat) clip at beat `12` yields left clip (`0..12`, `trim_end_sec = 6.0` at 120 BPM) and right clip (`start_beat = 12`, `trim_start_sec = 6.0`), both playable and Undo-able in 1 step.
- **POS-04 (`track.continue_clip` + Ghost Notes):** Continuing from `c1` creates blank `phrase_cont` (`metadata.prev_phrase_id == phrase_a`, inheriting `mask_phrase_id` & `time_sig`), opens it in Phrase Editor, and renders ghost notes from `phrase_a`'s final bar.
- **POS-05 (`track.quick_var_clip`):** `mode=oct_up` shifts notes `+12` semitones and swaps `c2` to the freshly rendered take; `mode=thin` reduces note density cleanly while keeping downbeat anchors.
- **NEG-01 (Split outside bounds):** `track.split_clip track_song c1 beat=0` or `beat=999` raises `ValueError` without mutating the track.
- **NEG-02 (Fork non-phrase clip):** Attempting `track.fork_clip` on a raw mic take (`origin=None`) or nested `track` clip fails cleanly with an informative error and leaves the graph untouched.
- **NEG-03 (Read-only derived track):** `track.fork_clip` / `track.split_clip` / `track.continue_clip` reject non-editable derived tracks cleanly (`ImmutableNodeError`).
