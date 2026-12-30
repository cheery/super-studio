# SPEC-098: Direct DAG-Click Live Editors for Procedural Chord (`phrase.chords`) & Rhythm (`phrase.euclidean`) Nodes

- **Status:** Active (`WRK-112`)
- **Seams:** `engine/runner_procedural.py`, `ui/cmd/procedural_lab.py`, `ui/gesso/phrase_score.py`, `ui/gesso/harmony_lab.py`, `ui/gesso/harmony_lab_draw.py`, `ui/gesso/euclid_editor.py`, `ui/gesso/lab.py`, `ui/gesso/handlers_editors.py`, `ui/gesso_app.py`

## 1. Problem & Goal

Live procedural `phrase.chords` and `phrase.euclidean` nodes are first-class DAG citizens, yet clicking one in the Left DAG Outliner, DAG Canvas, Revolver `Phrase` selector, Track clip `Edit`, or `ƒ Lab` `✎ Src` currently opens a read-only derived Piano Roll. Musicians have to detour into `ƒ Lab` and create/select a Motif Block just to edit chord progressions, beat durations, `@Key` modulations, voicings, octaves, local `◆ Own Key` locks, or Euclidean `(k, n, rot, step, bars, pitch)` parameters.

This spec makes clicking any live `phrase.chords` or `phrase.euclidean` node open the **exact same unified `♫ Chd` / `◎ Rhy` editor components** shared with `ƒ Lab`, bound directly to that node, with live in-place updates via `update_procedural_phrase` (strictly 1-step Undo, downstream `STALE` / cascade propagation, fail-closed validation), plus 1-click view switching (`♫ Chd | Piano | Steps | Sheet` or `◎ Rhy | Piano | Steps | Sheet`) and `☀ Thaw`.

## 2. Architecture & Contracts

### 2.1 Procedural Phrase Editor Mode & Dynamic View Tabs
- Helper `_phrase_procedural_editor_mode(phrase: Node | None) -> str | None`:
  - `"chords"` when `phrase` is derived with `origin.command == "phrase.chords"`.
  - `"euclid"` when `phrase` is derived with `origin.command == "phrase.euclidean"`.
  - `None` for editable, thawed, or other derived phrases (`phrase.arrange`, `phrase.transpose`, `phrase.counterpoint`, etc.).
- When focusing/switching to a phrase node (`_focus_node` / `_hook_node_selected` / render sync):
  - If `proc_mode == "chords"`, default `self.phrase_view_mode = "chords"` and sync `_lab_chd_*` directly from the node's `Derivation` inputs/params (`progression`, `bars`, `octave`, `voicing`, `gate`, `time_sig`, `key_override`).
  - If `proc_mode == "euclid"`, default `self.phrase_view_mode = "euclid"` and sync `_lab_euc_*` directly from the node's `Derivation` inputs/params (`k`, `n`, `rot`, `step_beats`, `bars`, `pitch`).
  - If `proc_mode is None`, never leave `self.phrase_view_mode` in `"chords"` or `"euclid"` — restore the phrase's saved `view_mode` (`"piano" | "steps" | "score"`).
- `phrase_view_tabs` dynamically exposes:
  - `phrase.chords`: `[("chords", "♫ Chd"), ("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet")]`
  - `phrase.euclidean`: `[("euclid", "◎ Rhy"), ("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet")]`
  - All other phrases: `[("piano", "Piano"), ("steps", "Steps"), ("score", "Sheet")]`
- Switching to `Piano`, `Steps`, or `Sheet` inspects the derived phrase notes in-place (with `Mask`, `⇄ CP`, `Key→#key`, `☀ Thaw`, `▶ Play Take`, etc. intact). Switching back to `♫ Chd` / `◎ Rhy` returns to the live procedural editor in 1 click.
- Clicking `☀ Thaw` converts the node to an editable raw phrase (`proc_mode` becomes `None`), automatically falling back to `"piano"` so individual notes can be edited immediately.

### 2.2 Shared Component Reuse (Zero Duplication with `ƒ Lab`)
- **Harmony (`♫ Chd`)**: `_render_lab_harmony_wide(..., direct_node=phrase)` renders the exact same Wide Harmony Studio (Step 1 Generate/Melody/Read, optional `→ Mod` & `♬ Keys` drawers, Step 2 up-to-16 color-coded Chord Cards + `◀`/`▶` reorder + `+ Bar`/`− Bar` + `Why?` + `Len: 1b..8b` + `★ Pin` + 6 auditioned Substitutes, Step 3 Meter/Bars/Oct/Voicing/Gate + `▶ Hear Progression` + `↻ Apply Chords`).
  - In Direct Mode (`direct_node is not None`), `✦ Drop on Board` is hidden (since the musician is editing the node directly, not a Motif Board) and the primary action is `↻ Apply Chords` (`btn_lab_chd_update`), while `→ Mod` and `♬ Keys` toggles sit cleanly in the Phrase Card header bar right beside the `phrase_view_tabs`.
  - `_sync_harmony_state_from_node(node)` is shared by both Direct Mode and `ƒ Lab`'s `_sync_lab_editors_from_selected_block()`.
- **Euclidean Rhythm (`◎ Rhy`)**: Shared `GessoEuclidEditorMixin` (`ui/gesso/euclid_editor.py`, inherited by `GessoLabMixin`) provides `_sync_euclid_state_from_node(node)`, `_render_euclid_editor(ctx, *, ix, iy, iw, max_y, sel_blk=None, direct_node=None)`, and shared handlers:
  - Compact layout (`iw < 480 px`, `ƒ Lab` sidebar): preserves existing `✦ Create + Drop on Board`, `⚡ Apply Rhythm to Block`, and `↻ Update Selected Euclid`.
  - Wide/Direct layout (`iw >= 480 px`, Direct DAG Phrase Editor): renders the same core controls (`k`, `n`, `rot`, `step`, `bars`, `pitch`, `btn_lab_euc_update`) plus tactile `−`/`+` steppers, classic rhythm presets (`Tresillo 3/8`, `Cinquillo 5/8`, `Bossa 5/16`, `Aksak 4/9`, `Gahu 7/16`, `Samba 7/12`), a large visual pulse strip with rotation marker, and `▶ Hear Rhythm` live audition.
- **Full-Width Body + Preserved Transport Chrome**: When `phrase_view_mode in ("chords", "euclid")`, the main card spans full content width (`cx..cx+cw`, hiding the Finnish Lyrics dock which is irrelevant to procedural chord/rhythm recipes) while keeping the top Composer Toolbar (rename, voice, seed, `☀ Thaw`, `⚡ WASM`, `✦ Render`) and bottom Take Bar (`Take: ...`, `⇄ CP`, `✦ Smart`, `▦ MIDI`, `▶ Play Take`) intact.

### 2.3 Atomic 1-Step Undo, `key_override` Live Editing & Fail-Closed Engine Seam
- `StudioRunner.update_procedural_phrase()` (`engine/runner_procedural.py`):
  - Captures a single pre-mutation graph snapshot so updating `progression` (or `k`/`n`/`rot` decimals) + derivation params + downstream CPU phrase cascade executes in **strictly 1 atomic Undo step**, and restores the exact pre-mutation snapshot on any validation failure (zero leaked orphan nodes, zero partial edits).
  - Supports `key_override` in `phrase.chords` updates:
    - Non-empty `key_override` sets `params["key_override"]` and disconnects `inputs["key"]` (detaching from `#project.key`).
    - Empty/`None` `key_override` clears `params["key_override"]` and re-attaches `inputs["key"]` to `#project.key` when present.
  - `phrase.edit_derivation` (`ui/cmd/procedural_lab.py`) maps `key_override=<key|none>` cleanly.
- **Live Auto-Commit in Direct Mode**:
  - Discrete widget edits in Direct Mode (clicking a Substitute, `+ Bar`/`− Bar`, `◀`/`▶`, `Len: 1b..8b`, `✦ Gen`, `✦ Fill`, `♪ From Mel`, `↓ Read Chords`, `✦ Gen Mod`, `→ Set @#N`, `×` clear mod, `◆ Own Key` toggle/root/mode, mini-keyboard `+ Add`/`↻ Replace`, presets, dropdown changes for meter/bars/oct/voicing/gate/step/pitch, Euclidean steppers/presets, or pressing Enter in `lab_chd_prog` / `lab_euc_*`) immediately commit to the bound node via `phrase.edit_derivation` (1-step Undo + downstream `STALE` propagation + live audio refresh).
  - Typing intermediate characters in `lab_chd_prog` or `lab_euc_k/n/rot` does **not** commit until Enter (`submitted=True`) or clicking `↻ Apply Chords` / `↻ Update Rhythm`.
  - After Undo/Redo or external change, if `(phrase.id, phrase.content_hash) != self._direct_proc_synced_sig`, the editor re-syncs cleanly from the node without clobbering in-progress edits when the node hash has not changed.

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Direct DAG-click on `phrase.chords` -> Live Substitute, Modulation, Voicing, Undo & `STALE`
1. Create a `phrase.chords` node `P_chd` (`I | V | vi | IV`, `C major`, `voicing=smooth`, `octave=3`) and render a realization `R_chd` from it.
2. Focus `P_chd` via `view.focus P_chd open_editor=True` (same path as Left DAG Outliner / Canvas click).
3. Assert `view_mode == "editor"`, `phrase_view_mode == "chords"`, `_lab_chd_prog == "I | V | vi | IV"`, and `_harmony_target_chord_node().id == P_chd`.
4. Click `btn_lab_chd_sub_0` (or change `lab_chd_voicing` -> `"spread"`, `lab_chd_oct` -> `"4"`, toggle `◆ Own Key` -> `"Ab major"`, set `@D_dorian` modulation).
5. Assert `P_chd` updates in-place (same node ID, updated notes/key_changes/voicing/octave), `R_chd` is now `STALE`, and **1 single `Undo`** restores `P_chd`'s exact previous progression, params, inputs, notes, and UI fields!

### `POS-02`: Direct DAG-click on `phrase.euclidean` -> Live Stepper/Preset Edit, Undo & View Switching
1. Create a `phrase.euclidean` node `P_euc` (`k=5, n=8, rot=0, step=0.5, bars=2, pitch=60`) and a downstream `phrase.transpose` child `P_tr`.
2. Focus `P_euc` via `view.focus P_euc open_editor=True`.
3. Assert `view_mode == "editor"`, `phrase_view_mode == "euclid"`, `_lab_euc_k == "5"`, `_lab_euc_n == "8"`.
4. Click `btn_euc_k_inc` (`k=6`) or a preset (`Bossa E(5,16)`). Assert `P_euc` updates in-place, downstream `P_tr` cascades cleanly, and **1 single `Undo`** restores exact `k=5, n=8` and `P_tr` notes.
5. Switch `phrase_view_tabs` to `"piano"` -> Piano Roll displays the derived Euclidean notes; switch back to `"euclid"` -> `◎ Rhy` editor returns; click `btn_thaw_phrase` -> node becomes editable and view automatically falls back to `"piano"`.

### `POS-03`: `ƒ Lab` Multi-Block Workflow Remains 100% Intact
1. Open `ƒ Lab`, create/drop a chord block and Euclidean block on a Motif Board, select block -> `♫ Chd` (`✦ Drop on Board` + `↻ Update Chords`) and `◎ Euc` (`✦ Create + Drop on Board` + `⚡ Apply Rhythm to Block` + `↻ Update Selected Euclid`) continue working identically.

### `NEG-01`: Invalid Chord Progression or Euclidean Params Fail Closed With Zero Orphan Leakage
1. On a bound `phrase.chords` node, submit an invalid progression `"ZZZ999 | ???"` -> `update_procedural_phrase` raises `ValueError`, graph node count, progression text node, phrase notes, and undo stack depth remain completely unchanged.
2. On a bound `phrase.euclidean` node, submit invalid `k=12, n=8` (`k > n`) via `phrase.edit_derivation` -> fails closed with zero partial `k`/`n` decimal mutation and zero extra undo entries.

### `NEG-02`: Raw / Thawed / Non-Chord Phrases Never Stick in `chords` or `euclid` View
1. While viewing a `phrase.chords` node in `"chords"` mode, click a raw editable phrase `P_raw` in the Outliner -> `phrase_view_mode` switches cleanly to `P_raw`'s saved view (`"piano"` / `"steps"` / `"score"`), showing only `[Piano | Steps | Sheet]`.
2. Clicking a `phrase.arrange` or `phrase.transpose` derived phrase opens in `"piano"` (not `"chords"` or `"euclid"`).
