# SPEC-085 — Phrase Editor Scissors (`✂ Cut` Tool & `phrase.split` Rapid Chain-Slicing)

## Problem
When a musician records a long MIDI performance (e.g., 32–48 bars) or composes a multi-section phrase in the Phrase Editor, there is no interactive Scissors (`✂ Cut`) tool or `phrase.split` command to slice a phrase into two clean musical phrases at an exact beat. Manually duplicating and deleting halves breaks creative flow, risks making existing rendered takes stale, and prevents rapid sequential slicing ("snip, snip, snip").

## Contract

### 1. Pure Core Split (`core/phrase_split.py`, `G06` pure stdlib)
- `split_phrase_payload(payload, cut_beat) -> tuple[dict, dict]`
  - Validates `0.0 < cut_beat < total_beats` where `total_beats = length_bars * beats_per_bar(time_sig)`; raises `ValueError` otherwise.
  - **Left half**:
    - Keeps all notes with `start_beat < cut_beat - 1e-6`.
    - Any note crossing `cut_beat` (`start_beat + dur_beats > cut_beat`) is cleanly trimmed to `dur_beats = max(0.0625, cut_beat - start_beat)` (no phantom duplicate attack on the right half).
    - `length_bars = max(1, ceil((cut_beat - 1e-6) / bpb))`.
    - Preserves `time_sig`, `language`, `rhythm_grid`, `key_changes` (`bar <= left_bars`), and `automations` overlapping `[0, cut_beat)`.
  - **Right half**:
    - Keeps all notes with `start_beat >= cut_beat - 1e-6`, shifted left by `-cut_beat` so the right half starts at beat `0`.
    - `length_bars = max(1, ceil((total_beats - cut_beat - 1e-6) / bpb))`.
    - Shifts `key_changes` (`bar > left_bars` → `bar - left_bars`, carrying forward any prior modulation active at `cut_beat` onto `bar=1`) and `automations` (`start_beat - cut_beat`).
  - **Inline lyrics**: when inline `lyrics_text` is non-empty (and no `lyrics_node_id`), splits words/lines proportionally at the syllable boundary matching `len(left_notes)` so vocal takes preserve aligned lyrics across both halves.
- `next_split_part_names(label, existing_names, *, in_place) -> tuple[str, str]`
  - Recognizes trailing ` Pt N` suffix to produce clean sequential names (`Foo Pt 1`, `Foo Pt 2`, `Foo Pt 3`, ...) without nested suffixes like `Foo Pt 2 Pt 1`, resolving collisions cleanly against `existing_names`.

### 2. CommandBus Verb (`ui/cmd/variations.py`)
- `phrase.split <phrase_id> beat=<float> [keep_orig=auto|true|false]`
  - Fail-closed on unknown/non-phrase node or out-of-range `beat` (no graph mutation, no empty undo entry).
  - **`keep_orig=auto` (default)**:
    - If `phrase` is **derived/immutable** OR has **any downstream nodes** (`g.downstream(phrase.id, recursive=False)` non-empty): keeps the original untouched (zero stale takes!) and creates two new editable phrases (`left_id`, `right_id`) atomically in **1 Undo step**.
    - If `phrase` is **editable** AND has **no downstream nodes**: mutates `phrase` in-place into the left half (`left_id = phrase.id`, preserving clean sequential naming) and creates one new editable phrase for the right half (`right_id`) atomically in **1 Undo step**.
  - Emits `on_phrase_split(left_id, right_id)` callback so the UI immediately chambers `right_id` in the Revolver (`selection_by_kind["phrase"] = right_id`, `focal_node_id = right_id`), resets `pr_left_beat = 0.0`, and keeps `✂ Cut` active for rapid sequential slicing.

### 3. Phrase Editor Interactive `✂ Cut` Tool (`ui/gesso/variations.py`, `phrase_score.py`, `handlers_input.py`)
- Prominent **`✂ Cut`** toggle button (`btn_pr_cut_mode`, amber when active) in the Phrase Editor top toolbar + keyboard shortcut **`C`** to toggle and **`Esc`** / right-click on Piano Roll to exit.
- While `✂ Cut` is active:
  - Hovering over the Piano Roll or Grid Ruler renders a live glowing amber vertical cut line at the snapped beat with a floating pill (`✂ B9 (32b)` on bar boundaries or `✂ B5.3 (18b)` mid-bar).
  - Left-clicking executes `phrase.split <phrase_id> beat=<snapped_beat>`, chambers the right half at beat `0`, and keeps `✂ Cut` ON for "snip, snip, snip" workflow.

## Worked Examples

### POS-01 — Rapid 3-Snip Chain on an Editable Phrase (`naps, naps, naps`)
- Start: Editable 16-bar phrase `"Violin Jam"` (no takes yet) with notes in bars 1–4, 5–8, 9–12, 13–16.
- Snip 1 (`beat=16`): `"Violin Jam"` → `"Violin Jam Pt 1"` (4b) + new `"Violin Jam Pt 2"` (12b, chambered in Revolver at `pr_left_beat=0`).
- Snip 2 (`beat=16` on `Pt 2`): `"Violin Jam Pt 2"` (4b) + new `"Violin Jam Pt 3"` (8b, chambered).
- Snip 3 (`beat=16` on `Pt 3`): `"Violin Jam Pt 3"` (4b) + new `"Violin Jam Pt 4"` (4b, chambered).
- Result: 4 clean 4-bar phrases (`Pt 1..Pt 4`), zero intermediate clutter, all notes preserved & normalized to beat `0`, 1-step Undo reverts each snip atomically.

### POS-02 — Non-Destructive Split on Phrase With Existing Take (or Derived Phrase)
- Start: 8-bar phrase `"Main Solo"` that already feeds `realization_0001` (`stale=False`).
- Snip 1 (`beat=16`, `keep_orig=auto`): `"Main Solo"` stays untouched (`8b`, `realization_0001` stays `stale=False`); creates editable `"Main Solo Pt 1"` (4b) and `"Main Solo Pt 2"` (4b, chambered).
- Crossing note `(start=14, dur=4)` is trimmed to `(start=14, dur=2)` on `Pt 1` and NOT duplicated onto `Pt 2`.

### NEG-01 — Out-of-Range Cut Beat Fails Closed
- `phrase.split phrase_0001 beat=0` or `beat=32` on an 8-bar `4/4` phrase (`total_beats=32`) returns `ok=False` with clear error message, zero graph changes, and zero undo stack mutation.
