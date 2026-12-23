# SPEC-029: Track Timeline Multi-Select, Copy/Paste/Duplicate & Cross-Lane Automation Drag (`WRK-033`)

**Status:** Verified (shipped)

> **Status:** Active (`WRK-033`)
> **Seams:** `ui/commands.py` ↔ `ui/gesso_app.py`

## 1. Purpose

Bring Track Arrangement Timeline editing up to full multi-clip/multi-automation DAW ergonomics:
1. **Cross-Lane & Horizontal Automation Drag:** Dragging any automation block moves it across beats AND across lanes, automatically updating `lane_id` and retargeting `channel` to the destination lane's `default_channel`.
2. **Multi-Select:** `Shift+Click` toggles clips/automations in the selection set; `Shift+Drag` on empty timeline space draws a marquee box selecting all intersecting clips and automations; `Ctrl+A` selects all items on the active Track.
3. **Group Drag, Copy, Paste, Duplicate & Multi-Delete:** Dragging any selected item moves the entire selected group together; `Ctrl+C`/`Ctrl+V`/`Ctrl+D`/`Delete` (plus explicit `Copy`/`Paste`/`Dup` Track bar buttons) copy, paste, duplicate, or delete multi-selected clips & automations atomically with full Undo/Redo. Pasted automations clone fresh `curve` nodes so editing a pasted curve never mutates the original.

---

## 2. Typed `CommandBus` Verbs (`ui/commands.py`)

- `track.move_auto <track_id> auto_id=<id> [beat=<f>] [lane=<lane_id>]`
- `track.move_many <track_id> [clips=c1,c2] [autos=a1,a2] dbeat=<f> [dlane=<int>]`
- `track.delete_many <track_id> [clips=c1,c2] [autos=a1,a2]`
- `track.paste_items <track_id> items_json=<json> [offset_beat=<f>]`

---

## 3. Worked Examples

- **POS-01 (Cross-Lane Automation Drag):** Dragging a `piano.gain_db` automation block from `lane_piano` down onto `lane_vocal` (`default_channel="lead_vocal"`) and right by 4 beats updates `lane_id == "lane_vocal"`, `channel == "lead_vocal"`, and `start_beat += 4`, with full Undo/Redo.
- **POS-02 (Multi-Select Group Drag + Copy/Paste/Duplicate):** Shift-selecting 2 clips + 1 automation block, moving them as a group (`track.move_many`), duplicating (`Ctrl+D`), copying (`Ctrl+C`) and pasting (`Ctrl+V`) produces independent cloned clips & cloned `curve` nodes at the destination beat, and `Delete` removes all selected items in one Undo step.
- **NEG-01 (Overlap Guard Preserved):** Moving an automation block onto a beat/channel already occupied by a same-param automation rejects cleanly via `OverlappingAutomationError` without corrupting state.
