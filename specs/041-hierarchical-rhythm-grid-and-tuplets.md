# SPEC-041 — Moldable Hierarchical Per-Phrase Rhythm Grid, Score Tuplets & Groove Tools (`WRK-046`)

**Status:** Verified (shipped)

> Shared-seam contract spanning `core/rhythm_grid.py`, `core/procedural.py`, `core/notation.py`, `ui/notation_draw.py`, `ui/commands.py`, and `ui/gesso_app.py`.

## Problem

A flat global `snap_beats` dropdown (`1/16`, `1/8`, `1/4`, `1/2`) cannot represent:
- **Triplets / Boogie-Woogie Swing** (`1/8T`, `66.7%` 2:1 shuffle) or nested subdivisions (`3` inside `2`, `2` inside `3`),
- **Local irregular subdivisions** (e.g., straight `1/8` beats 1–3 + a `3`-triplet or `5`-quintuplet fill on beat 4, or a `3:2` quarter-note triplet spanning 2 beats),
- **Asymmetric / Aksak bar groupings** (e.g., `[3, 3, 2]` inside a 4-beat bar, or `[2, 2, 3]` in `7/8`),
- **Exact Score Editor tuplet engraving** — without knowing the phrase's rhythmic subdivision tree, `core/notation.py` cannot distinguish intentional tuplets (`3`, `5`, `3:2`) from arbitrary offsets.

Additionally, `ƒ Lab` lacked a stackable `swing` transform, Piano Roll showed MIDI note names instead of `gestate_drums_v1`'s `drum_map`, `Finnish Lyrics & Guard` did not warn on `< 145 ms` ultra-fast vocal syllables, and `voice.create ... engine=wasm_synth cartridge=<id>` ignored `cartridge=`.

## Design Contract

### 1. Pure Stdlib Hierarchical Rhythm Grid (`core/rhythm_grid.py`, `G06` Clean)

Stored persistently on any `phrase` node inside `node.metadata["rhythm_grid"]` (so pure visual grid edits preserve Undo/Redo & documentation without falsely invalidating already-rendered audio takes until notes actually move, identical to `SPEC-037` Phrase Mask). When omitted/default, a phrase behaves 100% identically to standard uniform beat division.

Canonical JSON schema:
```json
{
  "default_subdiv": 2,
  "default_ratios": null,
  "spans": [
    {
      "start": 3.0,
      "end": 4.0,
      "div": 3,
      "ratios": null,
      "children": []
    },
    {
      "start": 4.0,
      "end": 6.0,
      "div": 3,
      "ratios": null,
      "children": [
        {"idx": 2, "div": 2, "ratios": null, "children": []}
      ]
    },
    {
      "start": 8.0,
      "end": 12.0,
      "div": 3,
      "ratios": [3.0, 3.0, 2.0],
      "children": []
    }
  ]
}
```

- **`default_subdiv`**: integer `1..12` (default `2` = `1/8`; `3` = `1/8T`; `4` = `1/16`; `6` = `1/16T`).
- **`default_ratios`**: optional list of positive weights of length `default_subdiv` (e.g. `[2.0, 1.0]` for `66.7%` boogie shuffle on `default_subdiv=2`, or `[0.6, 0.4]` for `60%` light swing).
- **`spans`**: non-overlapping local override spans `[start, end)` (`0 <= start < end`, `div in 1..12`, optional `ratios` of length `div`, optional recursive `children` keyed by 0-based child index `idx`).
- **Core pure operations**:
  - `normalize_rhythm_grid(raw)` → canonical dict (drops redundant spans, clamps `div ∈ [1, 12]`, validates positive ratios, enforces non-overlap).
  - `resolve_grid_lines(grid, total_beats, *, beats_per_bar=4.0)` → ordered list of `GridLine(beat, level, span_id)` where `level` ∈ `("bar", "beat", "primary", "nested")`.
  - `resolve_grid_cells(grid, total_beats, *, beats_per_bar=4.0)` → contiguous leaf `GridCell(start, end, dur, depth, is_tuplet, label)` covering `[0, total_beats)`.
  - `snap_beat_to_grid(grid, beat, *, total_beats, beats_per_bar=4.0, mode="nearest"|"floor")` → exact snapped beat (rounded to 4 decimals).
  - `cell_at_beat(grid, beat, *, total_beats, beats_per_bar=4.0)` → leaf `GridCell` containing `beat` (giving exact default note duration when clicking to draw a note!).
  - `set_grid_span(grid, start, end, div, *, ratios=None)` → returns new grid with `[start, end)` cleanly replaced/split (if `[start, end)` falls strictly inside an existing span's leaf cell, inserts a recursive child split instead of destroying the parent tuplet!).
  - `clear_grid_span(grid, start, end)` → removes any custom spans overlapping `[start, end)`.
  - `extract_tuplet_spans(grid, total_beats, *, beats_per_bar=4.0)` → list of `TupletSpan(start, end, actual_count, normal_count, label)` for every span whose `div` is non-power-of-two (e.g. `3`, `5`, `6`, `7`, `9`) OR spans non-unit beats (e.g. `3` across `2` beats → `"3:2"`).

### 2. Universal `swing_phrase()` & `ƒ Lab` `swing` FX (`core/procedural.py`)
- `swing_phrase(payload, *, amount=0.667, grid_beats=0.5, name="")`:
  - Warps notes falling near off-beat positions `(k + 0.5) * (2 * grid_beats)` toward `(k + amount) * (2 * grid_beats)` (`amount ∈ [0.50, 0.75]`), adjusting preceding on-beat note duration cleanly so swung grooves stay legato and non-overlapping.
- Registered in `VALID_BLOCK_FX_KINDS` (`"swing"`) and `evaluate_arrange_block()`, exposed as `+Swg` in `ƒ Lab`'s `ƒ FX` rack!

### 3. Score Editor Tuplet Engraving & Snapping (`core/notation.py` + `ui/notation_draw.py`)
- `EngravedTuplet(start_beat, end_beat, label, above)` added as optional field `tuplets: tuple[EngravedTuplet, ...] = ()` on `EngravedMeasure`.
- `engrave_phrase_to_measures(..., rhythm_grid=None)` extracts active `TupletSpan`s overlapping each bar that contain `>= 2` note/chord onsets (or notes with non-dyadic tuplet durations), attaches `EngravedTuplet` entries, and renders crisp vector brackets (`┌── 3 ──┐`, `┌── 5 ──┐`, `┌── 3:2 ──┐`) above/below the staff in `ui/notation_draw.py`!
- Clicking/drawing in Score Editor snaps using `snap_beat_to_grid()` + `cell_at_beat()` when a phrase carries a custom `rhythm_grid`.

### 4. CommandBus Verbs (`ui/commands.py`)
- `phrase.set_grid <phrase_id> [default_subdiv=<1..12>] [default_ratios=<r1,r2,...|none>] [span=<start:end>] [div=<1..12>] [ratios=<r1,r2,...|none>] [clear_span=<start:end>] [reset=true]`
  - Persists to `node.metadata["rhythm_grid"]` via `c.update_node_metadata` (Undo/Redo safe, works on both editable AND derived phrases!).
- `voice.create ... engine=wasm_synth [cartridge=<id>] [model=<id>]`:
  - Accepts `cartridge=` as alias for `model=` and defaults `wasm_synth` voices to the first discovered cartridge (not `"stage2_xl_super"`).

### 5. Phrase Editor UI Polish (`ui/gesso_app.py`)
- **Quick Snap Presets (`snap_sel`)**: `1/4`, `1/8`, `1/8T`, `1/16`, `1/16T`, `Sw 66%` — updates both `self.snap_beats` and the active phrase's `rhythm_grid` default cleanly!
- **Interactive Grid Ruler Strip** (`16 px` strip directly above the Piano Roll cells, `pr_grid_ruler` hit region):
  - Click a beat or drag across multiple beats (e.g. 2 beats for `3:2`) to highlight a target span (amber selection bar).
  - Compact action pills right in the Piano Roll sub-bar when a span is active (or quick beat-split): `÷2` `÷3` `÷4` `÷5` `Sw` `↺` (1 click applies `phrase.set_grid` to the selected span — or active beat — and right-clicking a beat on the ruler cycles `÷3 → ÷5 → Sw66 → Reset`!).
  - Dragging the internal amber handle of a 2-way weighted/swing span adjusts its swing ratio live (`50% .. 75%`).
  - Vertical Piano Roll grid lines render directly from `resolve_grid_lines()`, with subtle warm tinting on tuplet/weighted spans so musical structure is unmistakable at a glance!
- **Drum-Map Piano Roll Key Rail**: when the active Voice uses a WASM cartridge with `drum_map` (e.g. `gestate_drums_v1`), Piano Roll key labels display compact drum names (`Kick`, `Rim`, `Snare`, `Clap`, `ClHat`, `Tom`, `OpHat`, `Crash`, `Ride`, `Tamb`) instead of `C2`/`D2`/`D#3`!
- **Fast-Syllable Speed Guard (`Finnish Lyrics & Guard`)**: when active voice is `"vocal"` and any note carrying a syllable has duration `< 0.145 s` at current `#bpm`, display an amber warning (`⚠ Fast syllable (123ms < 145ms) — consonants may blur`).

## Worked Examples

### POS-1: Local Triplet Fill + Quarter-Note Triplet + Nested Subdivision
1. Phrase in `4/4` (`default_subdiv=2` = 8ths).
2. `set_grid_span(grid, 3.0, 4.0, 3)` → Beat 4 splits into `[3.0, 3.3333, 3.6667, 4.0]`; Beats 1–3 stay straight `1/8`.
3. `set_grid_span(grid, 4.0, 6.0, 3)` → Beats 5–6 split into a `3:2` quarter-note triplet `[4.0, 4.6667, 5.3333, 6.0]`.
4. `set_grid_span(grid, 5.3333, 6.0, 2)` → Recursively splits the 3rd cell of that quarter-note triplet into 2 equal sub-cells (`[5.3333, 5.6667, 6.0]`), preserving the parent `3:2` tuplet!
5. `extract_tuplet_spans()` emits `(3.0, 4.0, "3")` and `(4.0, 6.0, "3:2")`, and `engrave_phrase_to_measures()` draws `┌─ 3 ─┐` and `┌─ 3:2 ─┐` brackets in Score view.

### POS-2: Moldable Boogie Swing (`[2, 1]`) & `ƒ Lab` `swing` FX
1. Setting `default_subdiv=2, default_ratios=[2.0, 1.0]` puts every beat's off-beat line at `+0.6667` beats (`66.7%` boogie shuffle).
2. Applying `swing_phrase(straight_8ths, amount=0.667, grid_beats=0.5)` shifts every `0.5, 1.5, 2.5, ...` note cleanly to `0.6667, 1.6667, 2.6667, ...` while stretching preceding on-beat `0.5`-dur notes to `0.6667` so there are zero unnatural gaps.

### NEG-1: Invalid Ratios or Out-of-Bounds Span
1. `set_grid_span(grid, 4.0, 2.0, 3)` or `div=0` or `ratios=[1.0, -0.5]` raises `ValueError`, leaving existing grid unchanged.
2. Clearing a span (`clear_grid_span`) never deletes or mutates notes — notes remain at their canonical `Decimal` beats.
