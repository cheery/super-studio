# SPEC-035 — Focused Piano-Roll Motif Board (`ƒ Lab` + `phrase.arrange`, `WRK-040`)

**Status:** Verified (shipped)

## Problem

A whole-project node-wire graph of all `phrase` nodes degrades into clutter once a song or album has 50–300 phrases, and node boxes with mini-thumbnails do not let the composer directly see harmonic/melodic alignment on a shared Time × Pitch grid.

## Design Contract

### 1. Canonical `phrase.arrange` Motif Board Algebra (`core/procedural.py`, `G06` clean)
A focused Motif Board is a **standard canonical `phrase` node** derived via `command="phrase.arrange"`:
- `origin.inputs`: `{"phrases": tuple(unique_source_phrase_ids), "key": (key_node_id,)}`
- `origin.params`:
  - `blocks`: ordered list of non-destructive Motif Block dicts:
    - `block_id: str`
    - `phrase_id: str`
    - `start_beat: float` (`>= 0`)
    - `transpose: int` (chromatic semitone shift, `-36..+36`, default `0`)
    - `diatonic_shift: int` (diatonic scale-step shift in `#project.key`, `-14..+14`, default `0`)
    - `trim_start_beats: float` (`>= 0`, default `0.0`)
    - `trim_end_beats: float | None` (`> trim_start_beats`, default `None` = full source length)
    - `invert: bool` (default `False`)
    - `invert_diatonic: bool` (default `True`)
    - `retrograde: bool` (default `False`)
    - `time_scale: float` (`0.25..4.0`, default `1.0`)
    - `arp_pattern: str` (`""`, `"up"`, `"down"`, `"updown"`, `"chord"`, default `""`)
    - `arp_rate: float` (default `0.5`)
    - `harm_degree: int` (`0` = off, else diatonic harmony layer, default `0`)
    - `velocity_scale: float` (`0.2..1.5`, default `1.0`)
    - `mute: bool` (default `False`)
  - `length_bars: float` (minimum board bar length; auto-expands if placed blocks extend past it)
  - `time_sig: str` (default `"4/4"`)
- `evaluate_arrange_block(src_payload, block, *, key="C major") -> tuple[list[dict], float]`:
  - Pure deterministic evaluator returning `(transformed_notes_at_board_beats, block_duration_beats)` for both canonical phrase output AND exact visual block rendering on the Piano-Roll Motif Grid.
- `arrange_phrases(sources_by_id, blocks, *, key="C major", length_bars=None, time_sig="4/4", name="") -> dict`:
  - Sums all non-muted evaluated blocks into one sorted canonical `phrase` payload.

### 2. Runner, Server & `CommandBus` (`engine/runner.py`, `ui/server.py`, `ui/commands.py`)
- `StudioRunner.derive_phrase_arrange(...)` creates a `phrase.arrange` derived `phrase` node.
- `_eval_procedural_phrase_payload` + `_recompute_single_stale` support `phrase.arrange` so editing any source phrase in Piano Roll immediately updates every placed instance on the board (and `update_procedural_phrase` edits blocks in place with 1-step Undo and instant downstream cascade).
- `CommandBus` verbs:
  - `phrase.arrange [name=...] [bars=8] [seed_phrase=<pid>]`
  - `lab.add_block <board_id> phrase=<pid> [beat=0] [transpose=0] [diatonic_shift=0]`
  - `lab.update_block <board_id> block_id=<bid> [beat=...] [transpose=...] [diatonic_shift=...] [trim_start=...] [trim_end=...] [invert=...] [retrograde=...] [time_scale=...] [arp=...] [harm=...] [mute=...]`
  - `lab.dup_block <board_id> block_id=<bid> [beat=...]`
  - `lab.split_block <board_id> block_id=<bid> beat=<split_beat>`
  - `lab.delete_block <board_id> block_id=<bid>`
  - `lab.set_bars <board_id> bars=<n>`

### 3. Focused Piano-Roll Motif Board UI (`ui/phrase_lab_draw.py`, `ui/gesso_app.py`)
- Replaces the global whole-project `ƒ Lab` node-wire graph cleanly while keeping the Topbar 3rd lens **`[ƒ Lab]`** and keeping the Revolver Bar strictly pure for the 6 canonical node kinds.
- **Top Toolbar:** Board selector (`lab_board_sel`), board rename, `+ Board`, **`Chr | Dia`** pitch-drag mode toggle (default **`Chr`** chromatic semitones; `Shift` temporarily flips mode during vertical drag), Snap (`1/1`, `1/2`, `1/4`), `−b / +b`, Zoom `− / +`, `▶ Play`.
- **Left Searchable Motif Palette (`216 px`, scales to 500+ phrases):** `Search...` filter box, `+ Phr` / `+ Chd` / `+ Euc` quick source creation, wheel-scrollable phrase list with inline `▶` preview and green `+` drop-onto-board buttons (filtering out cycle-causing self/descendant phrases).
- **Center Focused Piano-Roll Motif Grid (`C2..E6` × `B1..Bn`):**
  - Left piano key rail, top bar ruler, scrolling live playhead, and translucent colored Motif Blocks displaying their **actual transformed MIDI notes** at their true pitches & beats.
  - Direct manipulation: horizontal drag = move in time, vertical drag = transpose (chromatic default, diatonic with `Dia` or `Shift`), left/right edge drag = non-destructive trim/slice, `Alt+Drag` = duplicate, double-click = open source phrase in `♪ Phrase` Editor, right-click = `NodeContextMenu`.
- **Bottom Compact Selected-Block Transform Bar (`34 px`):** `Dup`, `✂ Split`, `−1st/+1st`, `−8va/+8va`, `↕ Inv`, `⇄ Retro`, `×0.5/×2t`, `♫ Arp`, `♯ Harm`, `M`, `✎ Src`, `× Del`.

## Worked Examples (POS / NEG)

- **POS-01 (Focused Board Composition + Live Source Link):**
  - Create board `Main Theme` (`phrase.arrange`), drop `Phrase A` at beat `0`, `Tail 1` at beat `12`, duplicate `Phrase A` at beat `16` (`transpose=+7` chromatic OR `diatonic_shift=+2` in `C major`), invert it (`invert=True`), and split a block at beat `8` -> produces a valid canonical `phrase` whose notes match exact transformed pitches/timings, and editing a note in `Phrase A` automatically updates every block referencing `Phrase A` on recompute.
- **POS-02 (Interactive Drag & Searchable Palette at Scale):**
  - With 30+ phrases in the project, filtering the Left Motif Palette narrows visible rows cleanly, dragging a block horizontally moves `start_beat`, dragging vertically transposes chromatically by default (and diatonically when `Dia` mode is active), and dragging the right edge trims `trim_end_beats`.
- **NEG-01 (Cycle Prevention & Invalid Split):**
  - Adding a board into itself (`lab.add_block <board_id> phrase=<board_id>`) raises `CycleError` and is excluded from the Left Palette's `+` buttons.
  - Splitting a block outside `(start_beat, end_beat)` raises `ValueError`.
