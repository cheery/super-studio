# SPEC-101: Unified Direct `ƒ Board` Tab for `phrase.arrange`, `ƒ Gen` `+ ƒ Board` Creation & Streamlined Topbar (`Editor | Graph`)

- **Status:** Active (`WRK-115`)
- **Seams:** `ui/gesso_app.py`, `ui/gesso/phrase_score.py`, `ui/gesso/lab.py`, `ui/gesso/proc_fx_editor.py`, `ui/gesso/handlers_editors.py`, `ui/gesso/handlers_pointer.py`, `ui/gesso/zen_transport.py`, `ui/gesso/app_lifecycle.py`, `ui/gesso/harmony_lab.py`, `ui/gesso/chrome_modals.py`

## 1. Problem & Goal

With `WRK-112` (direct `♫ Chd` & `◎ Rhy` editors) and `WRK-113`/`WRK-114` (direct live `ƒ FX` & `ƒ SPLIT` strips above Piano Roll), 95% of `ƒ Lab`'s workflows now live directly on DAG phrase nodes inside Phrase Editor. Only `phrase.arrange` (Motif Board) still required switching into the separate top-level `ƒ Lab` mode tab — creating a split mental model and crowding the Topbar at `1024 px`.

This spec completes the single-model UX:
1. Focusing any `phrase.arrange` node opens it directly on a **`ƒ Board | Piano | Steps | Sheet`** tab inside Phrase Editor (rendering the exact same interactive Motif Board + Palette + Block FX Inspector, with Revolver, Outliner, Composer Toolbar, and Bottom Take Bar preserved).
2. Topbar `mode_tabs` simplifies from `[Editor | ƒ Lab | Graph]` to **`[Editor | Graph]`** (`44 px` reclaimed for `#bpm`, `#k`, `▶ Play`, `● Rec`), while the `view.lab` CommandBus verb remains 100% backward compatible for scripts and existing tests.
3. The `ƒ Gen` Compose modal (`show_compose`) exposes a 1-click **`✦ Motif Board`** creator (`btn_gen_board`) right alongside `✦ Chords` and `✦ Rhythm` so creating any live procedural source from scratch takes 1 click from Editor.

## 2. Architecture & Contracts

### 2.1 Direct `"board"` Procedural Mode
- `GessoStudioApp._phrase_procedural_editor_mode(phrase)` returns `"board"` when `phrase.is_derived` and `origin.command == "phrase.arrange"`.
- Focusing a `phrase.arrange` node sets `self.phrase_view_mode = "board"` and `self._lab_board_id = phrase.id`.
- `phrase_view_tabs` exposes `[("board", "ƒ Board"), ("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet")]`.
- Switching to `Piano` / `Steps` / `Sheet` inspects the flattened board notes and displays the `ƒ BOARD | ƒ Open Board →` strip (`btn_pfx_open_board` switches `self.phrase_view_mode = "board"` in place).
- Clicking `☀ Thaw` converts the Motif Board into an editable raw phrase and restores `"piano"` mode (`pr_y == 124.0`).

### 2.2 Embedded Motif Board Reuse (`ui/gesso/lab.py`)
- `_is_board_view_active(self) -> bool`: `True` when `self.view_mode == "lab"` OR `(self.view_mode == "editor" and self.phrase_view_mode == "board" and active phrase is phrase.arrange)`.
- `_render_phrase_lab(ctx, vw, vh, *, direct_rect=None, direct_board=None)`:
  - When `direct_rect is None`: renders identically in `view_mode == "lab"` (100% legacy parity).
  - When `direct_rect` is provided: lays out the Motif Board toolbar (omitting redundant `lab_board_sel`/`lab_board_rename`/`btn_lab_new_board` since the Composer Toolbar above already owns selection & rename), responsive Left Motif Palette (`168 px` when `cw < 860`, else `200 px`), Center Piano-Roll Motif Board, and Right Block FX / Chords / Euclid Inspector (`224 px` when `cw < 860`, else `252 px`) strictly inside `direct_rect`.
- `handlers_pointer.py` (Cut hover guide, `C` hotkey, `Esc`) and `zen_transport.py` (live animated playhead) gate on `self._is_board_view_active()`.

### 2.3 Topbar Simplification & `ƒ Gen` Board Button
- `ui/gesso/app_lifecycle.py`: `mode_tabs` renders `[("editor", ed_kind_lbl), ("canvas", "☍ Graph")]` (`x=246, w=148`), shifting `#bpm` (`x=398`), `#k` (`x=532`), `▶ Play` (`x=676`), and `● Rec` (`x=768`) left by `44 px` to relieve `1024 px` Topbar pressure.
- `ui/gesso/chrome_modals.py` & `ui/gesso/handlers_editors.py`: Section 1 of `ƒ Gen` adds `✦ Motif Board` (`btn_gen_board`, creating a `phrase.arrange` board seeded with the active phrase when available, closing `ƒ Gen`, and opening directly in `"board"` mode).

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Focusing `phrase.arrange` Opens Live `ƒ Board` Tab + Cut/FX/Tab-Switch/Thaw
1. Create a Motif Board via `phrase.arrange name="Lead Board" bars=4 seed_phrase=<src>` (or clicking `btn_gen_board` in `ƒ Gen`).
2. Focus it (`view.focus <bd_id> open_editor=true`) -> `view_mode == "editor"`, `phrase_view_mode == "board"`, `_is_board_view_active() is True`, `btn_lab_tool_cut` / `btn_lab_play_board` / `lab_palette` render inside Phrase Editor with zero overlap at `1280×720` and `1024×720`.
3. Switch `phrase_view_tabs` to `"piano"` -> Piano Roll shows flattened notes + `btn_pfx_open_board`; clicking `btn_pfx_open_board` switches back to `phrase_view_mode == "board"` in place.
4. Click `btn_thaw_phrase` -> creates editable copy, exits `"board"` to `"piano"`.

### `POS-02`: Streamlined Topbar & `view.lab` Backward Compatibility
1. Topbar `mode_tabs` has exactly 2 options (`editor`, `canvas`) with zero overlap against `#bpm`, `#k`, `▶ Play`, `● Rec` even at `1024×720`.
2. Executing `view.lab` via CommandBus still enters `view_mode == "lab"` cleanly for scripts and existing tests.

### `NEG-01`: Non-Board Phrases Never Stick in `"board"` Mode
1. Switching from a `phrase.arrange` node (`phrase_view_mode == "board"`) to a raw phrase, `phrase.chords`, or `phrase.euclidean` switches cleanly to `"piano"` / `"chords"` / `"euclid"`.
