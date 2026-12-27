# SPEC-084: Track Selection → Reusable Nested Section (`track.make_section` & `track.unpack_section`)

- **Work Card:** `WRK-091`
- **Status:** Active
- **Shared Seam:** `ui/cmd/variations.py` ↔ `ui/gesso/auto_tools.py` ↔ `ui/gesso/variations.py` ↔ `ui/gesso/track_mixer.py`

## Problem

Super Studio's Track engine already supports **nested sub-tracks** (placing a `track` node as a clip inside a parent `track` so sections like `A1`, `A2`, `B`, `C`, `Finale` can be duplicated, reordered, and edited in one place). However, creating a nested section from clips already arranged across lanes on a parent Track previously required ~6 manual steps.

## Contract

### 1. `track.make_section <track_id> clips=c1,c2,... [autos=a1,...] [name=<str>] [lane=<lane_id>] [open=true|false]`

- **Validation (fail-closed):**
  - `track_id` must exist, have `kind == "track"`, and `is_editable == True` (else `ValueError` / `ImmutableNodeError`).
  - `clips` must contain at least one existing `clip_id` on `track_id` (empty or unknown IDs raise `ValueError`).
  - Optional `autos` (comma-separated `auto_id`s) must reference existing automations on `track_id`.
- **Section Extraction:**
  - `min_beat = min(start_beat)` across all selected clips and selected automations.
  - `max_end_beat = max(start_beat + span_beats)` across selected clips (using exact core beats for `realization`s with trim, `length_bars * bpb` for `phrase`s and nested `track`s) and selected automations (`start_beat + dur_beats`).
  - `length_bars = Decimal(max(1, ceil((max_end_beat - min_beat) / bpb)))` using the parent Track's `time_sig`.
  - Copies only the parent lanes referenced by the selected clips & automations, preserving parent top-to-bottom lane order and routing (`lane_id`, `label`, `default_channel`, `default_voice_id`, `mute`, `solo`).
  - Shifts every selected clip's and automation's `start_beat` by `-min_beat` (clamped `>= 0`).
  - Auto-names the new child `track` node `"Section 1"`, `"Section 2"`, ... (collision-free across existing `track` nodes) unless `name=` is provided.
- **Parent Replacement & Atomic Undo:**
  - Removes the selected clips & automations from `track_id`.
  - Inserts one nested `track` clip on `track_id` at `start_beat = min_beat` on `lane` (defaulting to the topmost selected clip's lane), `channel = ""` (so inner clips keep their individual mixer channels), `source_node_id = realization_id = section_track.id`, `label = section_track.name`.
  - Collapses graph undo history (`_collapse_undo`) so **one `Ctrl+Z` restores all original clips/automations and removes the section track atomically**.
  - Audio mixdown before and after `track.make_section` is sample-identical (0 dB / `max_abs_diff < 1e-5`)!

### 2. `track.unpack_section <track_id> clip_id=<cid>`

- **Validation (fail-closed):**
  - `track_id` must be an editable `track`, `clip_id` must exist on `track_id`, and its `source_node_id` must reference an existing `track` node (`child_track`).
- **Unpacking:**
  - Ensures every lane referenced by `child_track`'s clips/automations exists on `track_id` (matching by `lane_id` first, then `default_channel`, else appending the lane).
  - Copies all clips and automations from `child_track`, shifts their `start_beat` by `+parent_clip.start_beat`, assigns collision-free `clip_id`/`auto_id`, removes the nested clip, and commits in 1-step Undo (leaving `child_track` intact in the DAG).

### 3. UI Entry Points (`ui/gesso/`)

1. **Track Bulk Selection Bar (`>= 2` items selected, `ui/gesso/auto_tools.py`):** Prominent emerald **`⊞ Section`** button (`btn_tr_make_section`) right next to `Dup`.
2. **Track Single-Clip Selection Bar (`1` clip selected, `ui/gesso/variations.py`):** **`⊟ Unpack`** (`btn_tr_unpack_section`) when the selected clip is a nested `track`, or **`⊞ Section`** (`btn_tr_make_section`) for regular clips.
3. **Track Right-Click Context Menu (`ui/gesso/variations.py`):** **`⊞ Make Section (N clips)`** on any selected clip(s), plus **`⊟ Unpack Section to Track`** on a nested `track` clip.
4. **Double-Click Nested Section Clip (`ui/gesso/track_mixer.py`):** Double-clicking a nested `track` clip opens that section Track directly in the Track Editor.

## Worked Examples

- **POS-1 (Multi-Lane Group → Section → Audio Parity → 1-Step Undo):**
  Select 3 clips across `lane_piano`, `lane_bass`, `lane_drums` starting at beat `32` (8 bars). Run `track.make_section track_song clips=c1,c2,c3`. Creates `Section 1` (`length_bars=8`, 3 lanes, clips at beat `0`), replaces `c1,c2,c3` on `track_song` with 1 nested clip at beat `32`. Offline mixdown matches pre-section audio (`max_abs_diff < 1e-5`). One `undo()` restores all 3 original clips and removes `Section 1`.
- **POS-2 (Unpack Section Back to Parent):**
  Run `track.unpack_section track_song clip_id=<nested_cid>`. Restores all 3 clips back onto `track_song` at beat `32`, leaving `Section 1` reusable in the DAG.
- **NEG-1 (Fail-Closed Empty / Invalid Selection & Non-Track Unpack):**
  `track.make_section track_song clips=` raises `ValueError`; `track.make_section track_song clips=nonexistent` raises `ValueError`; `track.unpack_section track_song clip_id=<realization_clip>` raises `ValueError`.
