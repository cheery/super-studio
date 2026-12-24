# SPEC-059 — Score Piano-Roll View with Multi-Instrument Ghost Notes (`WRK-066`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-066`
- **Owner:** Super Studio UI (`ui/gesso/score_roll.py`, `ui/gesso/phrase_score.py`, `ui/gesso/handlers_*.py`, `ui/commands.py`)

## Problem

In the Multi-Stave Partituuri (`score`) Editor, musicians currently only see engraved staff notation (`Sheet` view). When composing basslines, counter-melodies, harmonies, or rhythm sections against existing instruments in a multi-stave Score (for example writing an Acid 303 bassline underneath a Piano motif in `luonnos_2026-12-24_01`), a composer often wants a direct **Piano Roll** view inside the Score Editor that edits the currently selected staff's `phrase` while displaying all other staves' instruments as color-coded translucent **ghost notes** on the same beat-aligned pitch grid.

## Contract & Invariants

1. **Zero Canonical Schema Drift**: `score_view_mode` (`"sheet"` | `"roll"`), `sc_show_ghosts`, `_sc_hidden_ghost_staff_ids`, and `sc_roll_top_pitch` are pure transient UI view state; `studio.json` node schemas and `content_hash` values remain untouched.
2. **Score View Mode Switch (`Sheet | Roll`)**:
   - The Score Toolbar exposes a segmented mode switcher `score_view_tabs` (`Sheet` | `Roll`) and CommandBus verb `view.score_mode <sheet|roll|toggle> [ghosts=on|off|toggle]`.
   - `Sheet` preserves the existing multi-stave engraving behavior unchanged.
   - `Roll` replaces the engraving canvas with a full-height interactive Piano Roll for the selected staff (`_sc_selected_staff_id`) while keeping the Left Staff Rail, Score Toolbar, Staff Inspector Bar, horizontal zoom/scroll (`sc_left_beat`, `sc_px_per_beat`), live cyan playhead (`_build_transport_overlay`), and polyphonic `▶ Score` / `Space` playback synchronized.
3. **Color-Coded Multi-Instrument Ghost Notes**:
   - Every non-selected staff in the active `score` node renders its phrase's notes as translucent ghost rectangles tinted with that staff's palette color (dimmed further if the staff is muted), drawn **underneath** the active staff's opaque editable notes.
   - Users can toggle all ghosts via `btn_sc_ghosts` (`◉ Ghosts` / `◌ Ghosts`) or toggle individual staves' ghost visibility via the per-staff `◉`/`◌` micro-button (`sc_staff_ghost:{staff_id}`) in the Left Staff Rail.
   - Normal left-clicks on the piano roll grid always edit the active selected staff (allowing unisons and tight voice-leading directly over ghost notes). `Alt+Left-click` on a ghost note (or clicking any staff card in the Left Staff Rail) switches `_sc_selected_staff_id` to that instrument and auto-frames `sc_roll_top_pitch` if the target staff's notes lie outside the visible pitch window.
4. **Full Canonical Note Editing & Safe Read-Only Handling**:
   - All edits (`note.add`, `note.move`, `note.move_many`, `note.resize`, `note.delete`, `note.delete_many`, `note.paste`) route through `CommandBus` with full Undo/Redo and live Score playback refresh (`_sync_live_audio_if_needed`).
   - Editing a staff whose `phrase` is derived/immutable fails safely with a non-destructive toast prompting `Thaw ƒ` (never mutating derived nodes).
   - Vertical scrolling spans full 88 keys (`MIDI 21..108`) with `capture_wheel=True` on `score_roll_canvas` and `score_roll_vscroll`, plus colored pitch-register ticks along the vertical scrollbar showing where active and ghost instruments sit vertically.
5. **Glyph Safety (`T02`)**: All labels and micro-buttons use verified `DejaVuSans` glyphs (`◉`, `◌`, `✎`, `×`, `−`, `+`, `▶`, `■`, `✦`, `✓`, `↻`, `ƒ`) with zero missing-glyph tofu boxes.

## Worked Examples

### POS-01: Switch Score Editor to Piano Roll & Render Multi-Instrument Ghost Notes
- **Given** a `score` node (`score_0029`) with Staff 1 (`phrase_piano`, Eb4–G4) and Staff 2 (`phrase_0026`, Bass C2–C3), with Staff 2 selected.
- **When** the user runs `view.score_mode roll` (or clicks `Roll` in `score_view_tabs`).
- **Then** `app.score_view_mode == "roll"`, the Piano Roll renders Staff 2's editable notes on top and Staff 1's notes as translucent color-coded ghosts in `_sc_roll_ghost_boxes`, and `score_roll_canvas` + `score_roll_vscroll` hit regions are registered with `capture_wheel=True`.

### POS-02: Edit Active Staff Over Ghosts & Jump to Ghost Instrument
- **Given** `score_view_mode == "roll"` with Staff 2 (`phrase_0026`) selected.
- **When** the user left-clicks an empty cell at beat 6.0 / pitch 43, drags to resize, and then `Alt+Clicks` a Staff 1 ghost note (or clicks `sc_staff_row:staff_1`).
- **Then** `phrase_0026` receives the new note with full Undo/Redo, Staff 1's phrase remains untouched during Staff 2 edits, and switching to Staff 1 updates `_sc_selected_staff_id == "staff_1"` and auto-frames `sc_roll_top_pitch` into Staff 1's register.

### POS-03: Toggle Global & Per-Staff Ghost Visibility
- **Given** a 3-staff Score in `roll` mode with Staff 1 selected.
- **When** the user clicks `sc_staff_ghost:staff_2` to hide Staff 2's ghosts (keeping Staff 3 visible), and then toggles `btn_sc_ghosts` off/on.
- **Then** Staff 2's ghosts disappear while Staff 3's ghosts remain rendered; toggling `sc_show_ghosts = False` hides all ghosts cleanly without altering canonical `score` or `phrase` data.

### NEG-01: Editing a Derived Staff Phrase Fails Safely Without Mutating Graph
- **Given** a Score staff pointing to a derived (immutable) `phrase` node in `roll` mode.
- **When** the user left-clicks the Piano Roll grid or presses Delete.
- **Then** the derived phrase's notes and `content_hash` remain unchanged and the UI emits a clear read-only toast directing the user to `Thaw ƒ`.

### NEG-02: Invalid `view.score_mode` Argument Fails Closed
- **Given** the CommandBus receives `view.score_mode bogus`.
- **Then** the command returns `ok=False` with a clear validation message and leaves `score_view_mode` unchanged.
