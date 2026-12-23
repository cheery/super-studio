# SPEC-046 — Focus / Zen Mode with Pinned Background Track/Loop Transport & `↻ Resync` Bar (`WRK-053`)

- **Status:** Verified (shipped)
- **Work Card:** `WRK-053`
- **Owner Seams:** `ui/gesso/zen_transport.py`, `ui/gesso/__init__.py`, `ui/gesso_app.py`, `ui/gesso/chrome.py`, `ui/gesso/audio.py`, `ui/gesso/handlers_input.py`, `ui/commands.py`

## 1. Problem & Goal

While editing a Phrase, Lyrics, Score, or `ƒ Lab` board, musicians sometimes want a calm, uncluttered Focus/Zen canvas (hiding the DAG Outliner, busy Revolver lineage chain, and Command Bar) — while keeping a chosen backing Track or Loop section playing continuously underneath and pulling their latest phrase/take edits into the backing arrangement on demand with a single `↻ Resync` click.

## 2. Contracts & Invariants

### 2.1 Focus / Zen Mode Toggle (`view.zen` & `Tab` hotkey)
- `self.zen_mode: bool` (default `False`).
- Toggled via:
  - `Tab` key (when no modal is open and no modifier is held)
  - 1-click **`✦ Zen`** button (`btn_toggle_zen`) on the right edge of the Revolver Bar (and `✦ Exit Zen` in the slim Zen header strip)
  - `CommandBus`: `view.zen [on|off|toggle]`
- Entering Zen mode:
  - Saves prior `show_outliner` state and hides the DAG Outliner (reclaiming `+216 px` width for Phrase/Score/`ƒ Lab`).
  - Replaces the busy Revolver/lineage strip (`y = 50..80`) with a calm slim Zen header (`✦ Zen Focus · <Focal Name> · <BPM> BPM · <Key>` + `Tab · Exit Zen`).
  - Replaces the bottom Command Bar (`y = vh - 38..vh - 4`) with the slim **Pinned Background Track / Loop Mini-Transport & `↻ Resync` Bar**.
- Exiting Zen mode (`Tab`, `Escape` when no modal is open, `btn_toggle_zen`, or `view.zen off`):
  - Restores prior `show_outliner` state cleanly without interrupting active playback!

### 2.2 Pinned Background Track / Loop Mini-Transport (`view.pin_track`)
- `self._pinned_track_id: str | None` — defaults to the active Track (preferring a Track with clips) when `None`; selectable via `zen_pin_track_sel` dropdown or `CommandBus`: `view.pin_track <track_id|auto|off>`.
- Slim bottom bar (`y = vh - 38..vh - 4`) widgets:
  - **`▶` / `■` Play/Stop Pinned Track (`btn_zen_play`)**: starts/stops `play_mode == "track"` against the pinned Track while staying on the current Phrase/Score/`ƒ Lab` view!
  - **Pin Track Selector (`zen_pin_track_sel`)**: switch which Track plays underneath without leaving Zen Mode.
  - **Loop Toggle & Readout (`btn_zen_loop`)**: shows `↻ B1–B4` (when `_tr_loop_enabled` & `_tr_loop_range` set) or `↻ Full`, toggling `_tr_loop_enabled` instantaneously (`< 0.1 ms` via `gestate_host_loop`).
  - **Interactive Playhead Scrubber (`zen_scrubber`, `capture_drag=True`)**: displays Track bars, shaded loop selection bracket, live 30 Hz cyan playhead needle in `_build_transport_overlay()`, and click/drag seeking directly into `LiveAudioEngine.seek()`.
  - **1-Click `↻ Resync` (`btn_zen_resync`)**: shows amber `↻ Resync (N)` when `N` upstream takes used by the pinned Track are `STALE` (or calm cyan `↻ Resync` when up to date).

### 2.3 On-Demand `↻ Resync` (`track.resync`)
- `track.resync [<track_id>] [async=false]`:
  1. Cascades any stale CPU procedural phrases (`cascade_stale_procedural_phrases`).
  2. Collects stale `realization` nodes referenced by the pinned/target Track's flattened clips.
  3. Recomputes fast takes (`guide_synth`, `wasm_synth`, `track.bounce`, `mix.bounce`, `arrangement.render`, `fx.apply`) synchronously in place; for heavy GPU takes (`stem_synth`, `finnish_svs`, `acestep`), enqueues onto `enqueue_nodes` when `async=true` (or recomputes in place when `async=false`).
  4. Immediately rebuilds and hot-swaps the pinned Track into `LiveAudioEngine` (`_sync_audio_for_track(preserve_position=True)` with 40 ms click-free crossfade) while keeping playback position & loop bounds locked!
- Safe on project hot-swap (`WRK-051`): `_hook_project_switched()` resets `self._pinned_track_id = None` and exits/clears stale Zen transport bounds cleanly.

## 3. Worked Examples (`POS` / `NEG`)

### POS-01: `Tab` & `view.zen` Hide Chrome and Restore Outliner Cleanly
- Starting with `show_outliner=True`, pressing `Tab` (or running `view.zen on`) enters Zen mode (`zen_mode=True`, Outliner hidden, Piano Roll expands wider, bottom Zen mini-transport visible). Pressing `Tab` again (or `view.zen off`) restores `zen_mode=False` and `show_outliner=True`.

### POS-02: Pinned Track Plays Continuously & Scrubs While Editing a Phrase in Zen Mode
- With `track_song` populated and focal node on `phrase_piano`, entering Zen mode and clicking `btn_zen_play` starts `play_mode="track"` on `track_song` while staying in Phrase Editor (`focal_node_id == "phrase_piano"`), honors loop range `[0..8]` beats, and dragging `zen_scrubber` seeks `audio.position` smoothly.

### POS-03: Edit Phrase → Stale Count Surfaces → `↻ Resync` Recomputes & Hot-Swaps Backing Track
- After editing a note on `phrase_piano` (making its `guide_synth` take on `track_song` `STALE`), `zen_stale_count()` reports `>= 1` (button renders `↻ Resync (1)` in amber). Clicking `btn_zen_resync` (or running `track.resync`) recomputes the stale take in place, clears `STALE`, and hot-swaps the live backing audio while keeping playback running at the current position.

### NEG-01: Invalid `view.zen` or Non-Track `view.pin_track` Fails Closed
- Running `view.zen bogus` or `view.pin_track phrase_piano` returns `ok=False` without changing Zen mode or pinned Track state.
