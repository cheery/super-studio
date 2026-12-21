# SPEC-024: Track Lane Editing & Reordering + Mixer Channel Strip Reordering

**Status:** Implemented (`WRK-026`)
**Modules:** `ui/commands.py`, `ui/gesso_app.py`

## 1. Problem & Goals

Arranging and mixing real multi-stem projects (10+ lanes and channels) hits two direct workflow blockers:
1. **Track lanes are append-only:** After adding a lane, users cannot rename it, edit its `default_channel`, delete it, or move it up/down in the Track Timeline.
2. **Mixer channel strips are fixed in creation order:** Users cannot reorder `mix_board.payload["channel_ids"]` left/right to group vocals, drums, bass, and guitars together.

**Goals:**
- Typed, undoable `CommandBus` verbs for lane update/move/delete and mixer channel reordering.
- Zero silent data loss: deleting a non-empty lane requires explicit `reassign=true` (safely relocating clips & automations onto an adjacent remaining lane) or `force=true`, and deleting the last remaining lane is rejected.
- Direct, tactile UI controls in both Track Editor (Selected Lane Inspector bar + vertical lane-header drag) and Mixer Console (Channel Inspector `<`/`>` buttons + horizontal strip-header drag).

## 2. Command Contracts (`ui/commands.py`)

### 2.1 `track.update_lane`
- Syntax: `track.update_lane <track_id> lane_id=<id> [label=<str>] [channel=<key>] [update_clips=true]`
- Validates `track` is editable and `lane_id` exists.
- Updates `lane["label"]` (if non-empty `label` given) and `lane["default_channel"]` (if `channel` given).
- When `channel` changes and `update_clips=true` (default), updates `clip["channel"]` on clips on that lane whose channel matched the lane's previous `default_channel` (preserving any per-clip manual overrides).

### 2.2 `track.move_lane`
- Syntax: `track.move_lane <track_id> lane_id=<id> [dir=up|down] [index=<int>]`
- Moves the lane to `index` (clamped to `0..len-1`) or by `-1`/`+1` for `dir=up|down`.
- All clips and automations reference `lane_id` and remain 100% intact.

### 2.3 `track.delete_lane`
- Syntax: `track.delete_lane <track_id> lane_id=<id> [reassign=false] [force=false]`
- Rejects deleting the final remaining lane (`ValueError`).
- If clips or automations sit on `lane_id`:
  - `reassign=true`: moves all clips/automations on `lane_id` to the adjacent surviving lane (`lanes[max(0, idx - 1)]`).
  - `force=true`: removes clips/automations on `lane_id`.
  - Neither flag set: raises `ValueError` explaining the lane is non-empty.

### 2.4 `mixer.move_channel`
- Syntax: `mixer.move_channel <board_id> <channel_id> [dir=left|right] [index=<int>]`
- Reorders `board.payload["channel_ids"]` cleanly with full Undo/Redo and zero impact on channel payloads, sends, or FX chains.

## 3. UI Surfaces (`ui/gesso_app.py`)

1. **Track Editor Selected Lane Bar** (bottom bar under Timeline):
   - Inline `tr_lane_label_in` (Name, commit on Enter), `tr_lane_ch_in` (Channel key, commit on Enter), `↑` (`btn_tr_lane_up`), `↓` (`btn_tr_lane_down`), `× Del` (`btn_tr_lane_del`, uses `reassign=true` so zero clips are ever lost!).
   - Vertical left-drag on any lane header (`lx < TR_LANE_W`) smoothly reorders that lane via `track.move_lane ... index=<idx>`.
2. **Mixer Console Channel Reordering**:
   - `<` (`btn_mix_ch_left`) and `>` (`btn_mix_ch_right`) buttons in Channel Inspector header right next to `× Del`, keeping the moved channel scrolled into view.
   - Horizontal left-drag on any channel strip header (`mix_sel:<cid>`) reorders the strip across neighbor slots via `mixer.move_channel`.

## 4. Worked Examples (POS & NEG)

### POS-01: Track Lane Edit, Reorder & Non-Empty Delete with Reassign + Undo
1. Track has lanes `[lane_piano, lane_vocal, lane_auto]` with a clip on `lane_vocal`.
2. `track.update_lane track_song lane_id=lane_vocal label="Lead Vox" channel=vox` updates label, `default_channel`, and the clip's `channel` (`"lead_vocal"` → `"vox"`).
3. `track.move_lane track_song lane_id=lane_vocal dir=up` reorders lanes to `[lane_vocal, lane_piano, lane_auto]`; clip stays on `lane_vocal`.
4. `track.delete_lane track_song lane_id=lane_vocal reassign=true` deletes `lane_vocal` and relocates its clip onto `lane_piano` (0 clips lost); `undo` restores `lane_vocal` + clip placement cleanly.

### POS-02: Mixer Channel Reordering (`<`/`>` + Undo)
1. Board has `channel_ids = [ch_piano, ch_vocal, ch_room]`.
2. `mixer.move_channel mix_master ch_vocal dir=left` reorders to `[ch_vocal, ch_piano, ch_room]`.
3. Clicking `btn_mix_ch_right` restores `[ch_piano, ch_vocal, ch_room]`.

### NEG-01: Deleting Last Lane or Non-Empty Lane Without Flag Rejects Cleanly
1. `track.delete_lane` on a non-empty lane without `reassign=true` or `force=true` returns `ok=False` with zero mutation.
2. `track.delete_lane` when `len(lanes) == 1` returns `ok=False` with zero mutation.
