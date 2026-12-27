# SPEC-086 — Phrase Editor Paint Brush (`✎ Paint` Tool & Mask-Lock-Aware Horizontal Merge)

## Problem
In the Phrase Editor Piano Roll, clicking an empty grid cell currently adds a single grid-sized note and dragging moves that single note. Musicians sketching sustained pads, basslines, or rhythmic melodies over a Phrase Mask cannot sweep left-to-right to paint connected notes in one fluid gesture — nor automatically break a painted sweep across Phrase Mask gaps / non-chord regions when `Lock` is active.

## Contract

### 1. Pure Core Paint Solver (`core/phrase_paint.py`, `G06` pure stdlib)
- `phrase_mask_allowed_intervals(mask_payload, pitch, start_beat, end_beat) -> list[tuple[float, float]]`
  - Uses `compute_phrase_mask_spans(mask_payload)` (handling looping masks via modulo `total_beats`, including negative lead-in beats).
  - Returns sorted, merged, non-overlapping sub-intervals `[(a, b), ...]` inside `[start_beat, end_beat]` where `int(pitch) % 12` is permitted by the mask and `b - a >= 0.0625 - 1e-6`.
  - Contiguous mask spans that both allow `pitch % 12` (e.g. a common tone across `Em -> C`) coalesce seamlessly; real mask rests (`> 0.30` beats) or chord regions where `pitch % 12` is absent leave an exact gap.
- `build_paint_stroke_spans(segments, *, mask_payload=None, mask_enforced=False) -> list[dict]`
  - Input `segments`: ordered list of `(pitch, start_beat, end_beat)` cells/spans swept by the brush.
  - Same-pitch contiguous or overlapping left-to-right segments merge into one continuous held span `{"pitch": int, "start_beat": float, "dur_beats": float}`.
  - When `mask_payload is not None and mask_enforced` is True:
    - Each raw span is clipped against `phrase_mask_allowed_intervals(mask_payload, pitch, s, e)`.
    - Disallowed mask regions or rests split the painted sweep cleanly into separate notes on either side of the gap; cells wholly inside a disallowed region emit nothing.
  - When `mask_payload is None` or `mask_enforced` is False (`Free`):
    - No mask clipping occurs; sweeping left-to-right on a pitch produces one continuous merged note.
- `apply_paint_spans_to_notes(existing_notes, painted_spans, *, velocity=96, merge_existing=True, mask_payload=None, mask_enforced=False) -> tuple[list[dict], list[int]]`
  - Returns `(new_notes, affected_indices)` sorted canonically by `(start_beat, pitch)`.
  - Never mutates notes on pitches untouched by `painted_spans`.
  - When `merge_existing=True`:
    - Any existing note on the same pitch that overlaps or touches a painted span (`existing_end >= span_start - 1e-4 and existing_start <= span_end + 1e-4`) is coalesced with the painted span into one merged note (preserving existing note attributes like `velocity`, `syllable`, `shells`, `p_locks` when the existing note starts at or before the merged start).
    - **Mask-Lock Gap Invariant**: when `mask_payload is not None and mask_enforced`, two existing notes separated by a mask gap on that pitch are NEVER bridged across the gap because `painted_spans` itself never covers the disallowed gap.
- `parse_paint_spans(raw) -> list[dict]` / `format_paint_spans(spans) -> str`
  - Compact deterministic serialization `pitch:start:dur,...` (e.g. `64:0:4,64:6:2`) with fail-closed validation (`0 <= pitch <= 127`, `dur >= 0.0625`).

### 2. CommandBus Verb (`ui/cmd/variations.py`)
- `phrase.paint <phrase_id> spans=<p:s:d,...> [vel=96] [merge=true|false] [respect_mask=true|false]`
  - Fail-closed on unknown/non-phrase node, immutable/derived phrase, empty/malformed `spans`, or out-of-range velocity (`1..127`) — zero graph mutation, zero undo stack pollution.
  - When `respect_mask=true` (default) and the phrase has an active `metadata["mask_phrase_id"]` with `metadata.get("mask_enforce", True)`: resolves that mask node from the graph and enforces `build_paint_stroke_spans` + `apply_paint_spans_to_notes` against it.
  - Auto-expands `length_bars` cleanly only if a painted note extends past the current core end beat (never shrinking existing length).
  - Commits the entire brush stroke in **1 atomic Undo step** (`g.update_node(pid, payload=new_payload)`).

### 3. Phrase Editor Interactive `✎ Paint` Tool (`ui/gesso/variations.py`, `phrase_score.py`, `handlers_input.py`)
- Prominent **`✎ Paint`** toggle button (`btn_pr_paint_mode`, teal/emerald when active) in the Phrase Editor toolbar right beside `✂ Cut` (mutually exclusive with `✂ Cut`), plus hotkey **`B`** to toggle and **`Esc`** / right-click on Piano Roll to exit.
- While `✎ Paint` is active:
  - Shows a compact top-left Piano Roll status pill (`✎ PAINT · Mask Lock (Drag L→R)` when Mask+Lock is active, or `✎ PAINT · Drag L→R to merge` otherwise).
  - Left-click & drag sweeps across snapped grid cells (interpolating intermediate cells smoothly on fast drags so no cells are skipped):
    - Dragging **left-to-right on the same pitch** merges into a continuous held note (breaking cleanly at Mask+Lock gaps and resuming on the far side of the gap).
    - Moving **vertically to another pitch** starts a new note at that beat on the new pitch (melody painting in one continuous sweep), softly auditioning each newly started pitch.
    - Pulling **backward (right-to-left)** while still holding rewinds the active sweep cleanly before release for exact length control.
  - Draws live translucent glowing teal preview bars on the Piano Roll during the drag (including live gap breaks across Mask+Lock boundaries), and commits the entire stroke atomically on `pointer_up` via `phrase.paint` (1-step `Ctrl+Z` Undo).

## Worked Examples

### POS-01 — Left-to-Right Paint Without Mask (or Mask `Free`) Merges Into One Note
- Phrase: 4-bar `4/4`, snap `0.5b`, `Mask: Off` (or `Free`).
- User clicks `(beat=0.0, E4)` and drags right to `(beat=3.5, E4)` covering cells `[0.0..4.0)`.
- Result: 1 single note `E4 (64) @ beat=0.0, dur=4.0`, committed in 1 Undo step.

### POS-02 — Left-to-Right Paint With Mask + `Lock` Splits Cleanly Across Mask Gap
- Mask: `Em [0..4) | F [4..6) | Em [6..8)`. `Lock = True`.
- User drags left-to-right along `E4 (64)` from beat `0.0` to beat `7.5` (`[0.0..8.0)`).
- Because `E` is allowed in `Em` (`[0..4)` and `[6..8)`) and NOT allowed in `F` (`[4..6)`), the sweep emits TWO notes:
  1. `E4 @ beat=0.0, dur=4.0`
  2. `E4 @ beat=6.0, dur=2.0`
- Flipping Mask to `Free` and performing the exact same drag merges into ONE note `E4 @ beat=0.0, dur=8.0`.

### POS-03 — Vertical Movement Paints Melodic Line & Coalesces Existing Same-Pitch Notes
- Existing note: `E4 @ beat=0.0, dur=1.0`.
- User sweeps `E4` `[0.5..2.0)` then moves up to `G4` `[2.0..4.0)` (no mask gap).
- Result: `E4 [0.0..2.0)` (coalesced seamlessly with existing `E4`) + `G4 [2.0..4.0)`, 1-step `Ctrl+Z` restores original `E4 [0.0..1.0)` alone.

### NEG-01 — Derived/Immutable Phrase & Blocked-Only Stroke Fail Closed
- `phrase.paint` on a derived phrase returns `ok=False` with zero graph/undo mutation.
- Dragging strictly inside a Mask+Lock disallowed region (e.g. `E4` inside `F [4..6)`) commits zero notes, shows a non-destructive toast, and adds zero undo entries.
