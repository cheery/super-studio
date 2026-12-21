# Defect Ledger (`BUGS.md`)

> Rule: Register every non-trivial defect with a permanent `BUG-NNN` ID **before** fixing it. A bug may only be marked `fixed` once `Root cause:` and `Verification:` cite concrete evidence (a test, gate, or verified check).

## Open

*(None)*

## Fixed

### BUG-028: Scrolling/redrawing Gesso Studio editors is sluggish (`~70 ms/frame`) on real projects (~170 nodes) because `_render_outliner_rail` calls `O(N²)` `StudioApp.get_state()` + disk-scanning `discover_cartridges()` on every UI frame
- **Status:** fixed (2026-12-21)
- **Symptom:** Scrolling the drum/piano/outliner views on `/home/henri/super-studio-projects/test` (170 nodes) felt slow and sluggish (~14 FPS, `70.5 ms/frame`).
- **Root cause:** Three compounding bottlenecks profiled via `cProfile`: (1) `GessoStudioApp._render_outliner_rail()` and `_render_canvas_home()` called `self.controller.get_state()` on every single UI frame just to read 2–3 badge counts, serializing all 170 nodes and scanning disk (`discover_cartridges`, voice library, LoRA adapters) on every wheel tick; (2) `ProvenanceGraph.owner_ids()`, `downstream()`, and `is_stale()` rebuilt full-graph scans per call (`O(N²)` = 290k calls / 10 frames); (3) `_active_wasm_cartridge()` re-ran `discover_cartridges()` (reading & SHA-256 hashing `.wasm` files from disk) twice per Step Sequencer frame, and `_on_wheel` had a stray copy of the `step_grid` pointer block instead of bar paging. Added monotonic `ProvenanceGraph.version` + `O(N)` per-version `_owners_index`/`_children_index`/`_stale_cache` in `core/graph.py`, replaced `get_state()` in `_render_outliner_rail`/`_render_canvas_home` with `O(1)` version-cached `_hygiene_counts()`, cached `_get_wasm_cartridges()` with 5s TTL + import invalidation, and wired `step_grid` `capture_wheel=True` for smooth bar paging.
- **Verification:** Benchmarked `/home/henri/super-studio-projects/test` (170 nodes): Piano Roll dropped from **`70.56 ms/frame` → `2.04 ms/frame` (34.5× faster)**, Step Sequencer from **`59.28 ms/frame` → `1.82 ms/frame` (32.5× faster)**, and `StudioApp.get_state()` from **`~68 ms` → `8.01 ms`**; added `test_bug028_fast_render_loop_and_step_wheel_bar_paging` in `tests/test_step_sequencer.py`, verified full test suite + `tools/gate.py` 7/7 green.

### BUG-027: Derived nodes (derived phrases & decimals) miss the Delete button in `NodeContextMenu`
- **Status:** fixed (2026-12-21)
- **Symptom:** Right-clicking a derived `phrase` or derived `decimal` node omitted the `× Delete` action in `NodeContextMenu`.
- **Root cause:** Two defects in `ui/gesso_app.py`: (1) `NodeContextMenu` capped visible buttons and click handlers at `10` (`items[:10]` / `range(10)`), silently clipping `× Delete Phrase` off the bottom once derived phrases reached 11+ items; (2) the `decimal` branch of `_build_context_menu_items` omitted a `× Delete Node` action entirely (and the fallback `else` branch lacked `cascade=True` when downstream deps existed). Raised the menu slot capacity to `16` with compact `28 px` row spacing when `> 10` items and added cascade-aware `× Delete Node` across `decimal` and all other kinds.
- **Verification:** Verified `test_bug027_derived_nodes_have_delete_in_context_menu` in `tests/test_procedural_phrases.py` (clickable `× Delete` verified for both derived phrases and derived decimals) + `tools/gate.py` 7/7 green.

### BUG-026: Cyan Piano Roll playhead bar draws across non-Phrase editors (e.g. Voice Editor) during playback
- **Status:** fixed (2026-12-21)
- **Symptom:** Starting playback while in the Voice Editor (or Take / Value / Mixer editor) rendered the vertical cyan Piano Roll playhead bar across the active editor panel.
- **Root cause:** `GessoStudioApp._build_transport_overlay` (and `_build_render_overlay`) checked only `self.view_mode == "editor"` without checking `focal.kind`, drawing the Piano Roll playhead over `self._pr_rect` regardless of which Kind Editor was open. Scoped `_build_transport_overlay` strictly by `focal.kind`: `"phrase"` draws inside `_pr_rect`, `"track"` draws inside `_tr_rect`, `"mix_board"`/`"mix_channel"`/`"fx_chain"` draws live per-channel VU peak bars, and all other kinds draw only the Topbar peak meter.
- **Verification:** Verified `test_bug026_playhead_scoped_strictly_to_active_timeline_editor` in `tests/test_track_and_mixer_editors.py` (0 cyan playhead on Voice & Mixer, present on Phrase & Track), full suite `63 passed`, and `tools/gate.py` 7/7 green.

### BUG-025: Stem Synth fails to render from Gesso Voice Editor because instrument class names are written to `model_ref` instead of `stem_synth_v1` + `default_params["instrument"]`
- **Status:** fixed (2026-12-21)
- **Symptom:** Selecting `Stem Synth v1 (58.5M)` in the Gesso Voice Editor (e.g. `Voice 3` in `/tmp/super-studio-gesso-test`) and clicking `✦ Render` failed with `FileNotFoundError: Finnish SVS checkpoint 'cello' not found`.
- **Root cause:** `ui/gesso_app.py` and `ui/commands.py` wrote instrument names (`"cello"`, `"piano_ballad"`, etc.) into `voice.payload["model_ref"]` instead of keeping `model_ref="stem_synth_v1"` and storing the instrument class in `default_params["instrument"]`. Fixed `ui/commands.py` (`voice.create`/`voice.update` + `forced_role_for_engine`) and `ui/gesso_app.py` (reordered Voice Editor to `Engine → Instrument/Model → Role`, with `voice_stem_inst_sel` listing all 12 `STEM_INSTRUMENTS` against `stem_synth_v1.pt` and locking `Role` whenever the engine/model determines it), and added backward-compatible fallback in `engine/stem_engine.py` so existing voices with instrument-named `model_ref` resolve `stem_synth_v1.pt` + the matching instrument class immediately.
- **Verification:** Verified real end-to-end Intel Arc XPU render on a copy of `/tmp/super-studio-gesso-test` (`voice_0025` + `phrase_piano` -> `9.18s`, `instrument='cello'`, `oct_fold=0.9685` in `6.4s` gen), added `test_bug025_stem_synth_model_ref_and_engine_forces_role` in `tests/test_revolver_and_editors.py` (`59 passed`), visually inspected `voice_editor_stem.png` & `voice_editor.png`, and confirmed `tools/gate.py` 7/7 green.

### BUG-023: DAG Outliner rail cannot be scrolled because row `hit_region`s block the scroll container's `capture_wheel`
- **Status:** fixed (2026-12-21)
- **Symptom:** Scrolling the mouse wheel over the Left DAG Outliner rail did not scroll the node list, and the `224 px` rail consumed excess horizontal screen estate.
- **Root cause:** `~/gesso/crates/gesso-window/src/notebook.rs::on_wheel_v3` checked only the single topmost `HitRegion` returned by `hit_test_regions()`; because `outliner:<node_id>` rows sit above `outliner_scroll` with `capture_wheel=false`, wheel events over any row were dropped instead of falling through to `outliner_scroll`. Updated `on_wheel_v3` to iterate `hit_regions` top-down for the topmost region with `capture_wheel == true`, tightened `OUTLINER_W` from `224 px` to `192 px` (+32 px back to editors), added fractional wheel scrolling (`_outliner_scroll_accum`), and rendered a visible vertical scrollbar thumb whenever the list overflows.
- **Verification:** Rebuilt `~/gesso` (`cargo test --workspace --offline --release` + 14/14 Python tests + 8/8 gates PASS); verified `test_bug023_outliner_wheel_scroll_bug024_piano_roll_hscroll_and_text_drag_select` in `tests/test_revolver_and_editors.py` (`55 passed`), visually inspected `revolver_outliner.png` & `hscroll_outliner.png`, and confirmed `tools/gate.py` 7/7 green.

### BUG-024: Piano Roll lacks horizontal scrolling when zoomed in or editing multi-bar phrases
- **Status:** fixed (2026-12-21)
- **Symptom:** Zooming in on the Piano Roll clipped beats beyond the right edge with no horizontal scrollbar or horizontal wheel panning.
- **Root cause:** `GessoStudioApp` rendered Piano Roll beats fixed at `beat = 0.0` with no `pr_left_beat` offset, horizontal wheel handling, or draggable horizontal scrollbar. Added `pr_left_beat` horizontal scroll state, inner clipping right of `KEY_RAIL_W` (so partially scrolled notes never overlap the keyboard rail), `B1/B2/…` bar headers, horizontal wheel panning (`dx`, `Shift+Wheel`, `Alt+Wheel`; `Ctrl+Wheel` zooms), and an interactive draggable bottom horizontal scrollbar (`piano_roll_hscroll`, `PR_HSCROLL_H = 12 px`) with exact beat/pitch mapping in `_local_to_beat_pitch`, `_hit_test_note`, and `_build_transport_overlay`.
- **Verification:** Verified `test_bug023_outliner_wheel_scroll_bug024_piano_roll_hscroll_and_text_drag_select` in `tests/test_revolver_and_editors.py` (horizontal scroll via `Shift+Wheel`, touchpad `dx`, scrollbar drag, and exact scrolled note placement) + `test_spec014_example_1` (`55 passed`), visually inspected `hscroll_outliner.png`, and confirmed `tools/gate.py` 7/7 green.

### BUG-022: Right-clicking inside the Lyrics or Voice Caption `TextArea` does not open `NodeContextMenu`
- **Status:** fixed (2026-12-21)
- **Symptom:** Right-clicking directly inside the Lyrics text box (Phrase Editor) or Voice Caption text box (Voice Editor) did not open the universal `NodeContextMenu`.
- **Root cause:** `ui/gesso_app.py` registered `hit_region("node:<id>", ...)` only over the 32–34 px header strip above `lyrics_area` / `voice_caption_area`, omitting the `TextArea` rect itself. Extended `hit_region` over the full header + `TextArea` rect in `_render_phrase_editor`, `_render_voice_editor`, and `_render_value_editor`.
- **Verification:** Verified in `test_wrk020_outliner_rail_local_lineage_and_bug022_textarea_right_click` in `tests/test_revolver_and_editors.py` (right-click inside `lyrics_area` opens menu on `lyrics_node_id`; right-click inside `voice_caption_area` opens menu on `caption_node_id`; `54 passed`, `tools/gate.py` 7/7 green).

### BUG-021: Render/Guide button throws `ModuleNotFoundError: No module named 'soundfile'` under system `python3`, and Render Bar Seed field is not a DAG node
- **Status:** fixed (2026-12-21)
- **Symptom:** Clicking `✦ Render` or `⚡ Guide` in `python3 -m ui --gesso` threw an error under system `python3` (which lacks `soundfile`), and right-clicking the Render Bar's Seed/RNG field did not open the universal `NodeContextMenu`.
- **Root cause:** (1) `engine/audio_io.py` unconditionally imported `soundfile` with no stdlib `wave` fallback for `.wav` files; (2) `GessoStudioApp` stored `seed_value` as a bare Python `int` rather than a DAG `decimal` node with a right-clickable `hit_region`. Added pure-stdlib `wave` fallback in `engine/audio_io.py` (`_read_wav_stdlib`/`_write_wav_stdlib`), backed the Render Bar Seed field by a real DAG `decimal` node (`_ensure_seed_node`) with a universal right-clickable `hit_region` + amber `ƒ#` derived indicator (preserving `BUG-011` per-take isolation), added content-addressed ship-anchor lookup (`StudioRunner.find_anchored_realization`, `StudioApp.resolve_render_anchor`, `GessoStudioApp._sync_render_anchor`) so already-derived `(phrase, voice, seed)` clips are pointed to immediately without re-deriving duplicates, and added `× Delete Phrase` (with cascade when downstream deps exist) to the Phrase context menu.
- **Verification:** Added `test_bug021_render_ship_anchor_seed_context_menu_and_delete_phrase_from_editor` in `tests/test_gesso_studio_headless.py` (`48 passed in 4.59s`), visually inspected `focused_composer.png`, and confirmed `tools/gate.py` 7/7 green.

### BUG-018: Context menu opens far away from mouse and Piano Roll hit boxes are vertically misaligned on Wayland
- **Status:** fixed (2026-12-21)
- **Symptom:** During live Wayland testing of `python3 -m ui --gesso`, right-clicking a node opened the `NodeContextMenu` far away from the mouse pointer, and clicking notes/rows in the Piano Roll did not align with the rendered note boxes.
- **Root cause:** Two compounding defects: (1) `~/gesso/crates/gesso-window/src/notebook.rs` emitted raw physical `screen_pt` on `PointerDown`/`PointerMove`/`PointerUp`/`Wheel`/`FileDrop` instead of logical `screen_pt / ui_scale`, `lib.rs` did not emit `on_viewport_resize` on window startup/`ScaleFactorChanged`/`adjust_ui_scale`, and `ui/gesso_app.py` laid out screen coordinates against physical `ctx.viewport` instead of logical `ctx.logical_viewport` (causing `1.25×`–`2×` HiDPI drift on Wayland); (2) `ui/gesso_app.py` registered `hit_region("piano_roll", px, py + PR_HEADER_H, ...)` starting below the 28px header while `_local_to_beat_pitch` and `_hit_test_note` still subtracted `PR_HEADER_H`, shifting every Piano Roll click/hit vertically by 28 logical pixels (~1.5–2 pitch rows). Fixed all three in `~/gesso` (`logical_screen_pt`, startup/DPI `on_viewport_resize`, `ctx.logical_viewport`) and `ui/gesso_app.py` (`_logical_viewport()`, zero-offset `ly` mapping in `_local_to_beat_pitch` and `_hit_test_note`).
- **Verification:** Rebuilt `~/gesso` (`cargo build --release --offline`, `81` Rust tests + `14` Python tests + `8/8` gates PASS, including `logical_screen_pt_normalizes_by_ui_scale`); added exact pitch-row click/delete assertions and `test_bug018_hidpi_logical_viewport_and_context_menu_placement` in `tests/test_gesso_studio_headless.py` (`47 passed`, `tools/gate.py` 7/7 green).

### BUG-019: Text overflows `TextInput`/`TextArea`/widget boxes and does not scroll horizontally when typing past the box edge
- **Status:** fixed (2026-12-21)
- **Symptom:** Typing long text into `TextInput`/`TextArea` boxes in Gesso UI did not scroll horizontally to keep the caret visible, and long widget labels/text visually overflowed box borders.
- **Root cause:** `~/gesso/crates/gesso-window/src/notebook.rs` rendered `TextInput` and `TextArea` starting at fixed `cx + pad_x` with zero horizontal scroll offset, clipped to the outer border instead of the inner padded rect, and omitted single-line inner clipping on `Button`/`Dropdown`/`SegmentedTabs`. Added `text_input_hscroll()` caret-tracking horizontal scroll (matching both rendering and click-to-caret placement) + inner padded `push_clip` on `TextInput` and `TextArea`, added clean single-line inner clips on `Button`/`Dropdown`/`SegmentedTabs`, and truncated warning pill copy in `ui/gesso_app.py`.
- **Verification:** Verified `text_input_hscroll_tracks_caret_past_inner_width` in `~/gesso` (`cargo test --workspace --offline --release` PASS), long-string `phrase_rename` typing test in `tests/test_gesso_studio_headless.py` (`47 passed`), visual inspection of `focused_composer.png`, and `tools/gate.py` 7/7 green.

### BUG-020: Canvas-First home gives no visual indicator on the DAG canvas showing which node card is currently selected for editing
- **Status:** fixed (2026-12-21)
- **Symptom:** Clicking a card on the Canvas-First DAG updated the right-side Node Inspector text, but nothing on the canvas card itself highlighted which node was selected.
- **Root cause:** `GessoStudioApp._render_canvas_home` never drew a visual selection indicator on the active `self.selected_entity_id` card. Added a world-space `canvas_selection` overlay drawing a glowing `#38BDF8` frame + `"★ SELECTED"` top pill around the selected card plus `"▸ "` title prefix & `"★ SELECTED"` badge (cleared cleanly when switching to Focused Editor).
- **Verification:** Verified `"canvas_selection"` in `ui.inspect()["overlay_layers"]` in `tests/test_gesso_studio_headless.py` (`47 passed`), visually inspected `canvas_home.png`, and confirmed `tools/gate.py` 7/7 green.

### BUG-017: Voices lens reads nonexistent `state.serverState` (hiding all studio/custom singers), Piano Roll cuts off at `C3` (`minPitch=48`), and `editingInComposer` skips `drawPianoRoll()`
- **Status:** fixed (2026-12-20)
- **Symptom:** During real UI composing (`/tmp/oma-biisi`), the user could not select their baritone voice (`henri_vocal.wav`), the Piano Roll did not go low enough for baritone/bass notes (`< C3`), and the Piano Roll stayed stale/blank after changing phrase/bars until clicking the canvas.
- **Root cause:** Three UI defects in `ui/static/app.js`: (1) `renderVoicesLens()` read `state.serverState?.voice_library` / `stem_instruments` instead of `state.data`, so the Studio Singer Reference dropdown was always empty; (2) `state.pianoRoll.minPitch` was hardcoded to `48` (`C3`), excluding baritone (`B2`) and bass/cello (`C2..B2`) notes; (3) `renderAll()` skipped `renderComposerControls()` (and thus `drawPianoRoll()`) whenever any input/select inside `#lens-composer` had focus, leaving the canvas un-redrawn until clicked. Fixed all three: switched to `state.data`, expanded Piano Roll range to `C2..E6` (`36..88`), and always invoke `drawPianoRoll()` inside `renderAll()` when `activeLens === "composer"`.
- **Verification:** Verified `node --check ui/static/app.js` OK, `pytest -q tests/test_studio_ui_api.py` (`11 passed`), and `tools/gate.py` 7/7 + `--self-test` green.

### BUG-016: `svs_worker.py` and `stem_worker.py` only attenuate `reference_audio_path` when `peak > 0.95` instead of peak-normalizing quiet recordings to training level (`0.89`)
- **Status:** fixed (2026-12-20)
- **Symptom:** Zero-shot cloning from quiet user/studio mic recordings (`henri_vocal.wav` at `peak=0.260`, `human_alto_en.wav` at `peak=0.075`, `human_soprano_de.wav` at `peak=0.058`) shifted `ref_mel` down by `-1.23` to `-2.73` log-mel units below the training distribution (`peak=0.89`), causing `ZeroShotTimbreEncoder` to synthesize muffled, low-articulation vocals.
- **Root cause:** Both `engine/svs_worker.py` and `engine/stem_worker.py` only attenuated reference clips when `pk_r > 0.95`, leaving quiet clips un-normalized while all training clips in `fi_svs_v1`, `gtsinger_v2`, and `stem_v1` are peak-normalized to `0.89` (`-1 dBFS`). Extracted shared `prepare_reference_mono()` in `engine/audio_io.py` that converts to mono at `target_sr`, caps length, and peak-normalizes any non-silent clip (`peak > 1e-4`) to `0.89`, and wired both workers to call it (plus `local_files_only=True` fast-path for cached BigVGAN).
- **Verification:** Added `test_bug016_prepare_reference_mono_peak_normalizes_quiet_and_loud_refs` in `tests/test_svs_engine.py`, verified full `pytest -q tests` + `tools/gate.py` 7/7 + `--self-test` green, and ear-verified A/B vocal renders on `henri_vocal.wav` (`/tmp/henri-clarity-ab/`).

### BUG-015: `core/kinds.py:_normalize_voice` silently strips `reference_audio_path` and `StudioRunner._resolve_timbre_ref_path` never reads it
- **Status:** fixed (2026-12-20)
- **Symptom:** Setting `reference_audio_path` on a `voice` node (for zero-shot SVS 2.0 singer cloning or Stem Synth timbre cloning) silently dropped the field on `update_node()` / `save_json()`, causing renders to fall back to `null_timbre` instead of cloning the selected artist clip.
- **Root cause:** `_normalize_voice` in `core/kinds.py` only whitelisted `timbre_ref_sha` and `timbre_ref_node_id`, omitting `reference_audio_path`; likewise `StudioRunner._resolve_timbre_ref_path` in `engine/runner.py` never checked `voice.payload["reference_audio_path"]`. Added canonical `reference_audio_path` preservation in `_normalize_voice` and file-path resolution in `_resolve_timbre_ref_path`.
- **Verification:** Added `test_bug015_voice_reference_audio_path_persists_and_resolves` in `tests/test_svs_engine.py`, `node --check ui/static/app.js` OK, `pytest -q tests` green, and `tools/gate.py` 7/7 + `--self-test` green.

### BUG-014: `svs_planner.plan_phrase_frames` crushes onset consonants down to 12–23 ms (1–2 frames) whenever the preceding syllable ends in a coda consonant
- **Status:** fixed (2026-12-20)
- **Symptom:** Step 10k/15k SVS benchmark evals dropped every post-coda consonant (`Mus[t]aa`, `Täh[t]i`, `kuusen [l]at[v]assa`, `ul[k]ona`, `[p]el[k]kää`, `Ka[t]karapukon[s]ertto`, `[k]aikuu`, `[p]äässä`), stalling Whisper CER at ~22% despite 96.7% exact pitch fidelity.
- **Root cause:** When a syllable had an onset consonant immediately following a previous syllable's coda consonant, `plan_phrase_frames()` in `engine/svs_planner.py` failed to trim the previous short coda, snapped `onset_actual_start = prev_end_sec == nt.start_sec`, and computed `onset_actual_end = max(onset_actual_start + 0.015, nt.start_sec)`, crushing post-coda onsets down to `12–23 ms` (1–2 BigVGAN frames). Fixed by distinguishing rest/open-vowel anticipation from post-coda onset placement: after a coda consonant, the onset starts cleanly at `prev_end_sec` and preserves its full realistic duration (`55–70 ms` short, `115 ms` geminate) into the start of the current note without overwriting the coda.
- **Verification:** Added `test_bug014_coda_followed_by_onset_never_crushes_consonants` in `tests/test_svs_planner.py` (`15 passed`), verified *Musta Joulu* (`t: 23ms→70ms`, `t: 12ms→58ms`, `l: 23ms→70ms`) & *Katkarapukonsertto* (`k: 23ms→70ms`, `s: 12ms→70ms`, `k: 12ms→58ms`), and `tools/gate.py` 7/7 + `--self-test` green.

### BUG-013: Clicking the Piano Roll does not blur previously focused menus/inputs, so pressing Space activates dropdowns/buttons instead of playing the melody
- **Status:** fixed (2026-12-20)
- **Symptom:** After using any `<select>` dropdown, `<input>`, or button in Composer and then clicking the Piano Roll canvas, pressing `Space` opened/activated the previously focused menu or button instead of playing the melody.
- **Root cause:** `#pianoRollCanvas`'s `mousedown` handler called `e.preventDefault()` (to block browser drag selection from `BUG-004`), which also suppresses the browser's default focus change on click, leaving `document.activeElement` stuck on the previously focused `<select>`/`<input>`/`<button>` (and `<canvas>` lacked `tabindex="-1"`). Added `tabindex="-1"` to `#pianoRollCanvas` (`outline: none` in CSS), added `focusPianoRoll()` (explicitly blurring `document.activeElement` and focusing the canvas with `{ preventScroll: true }`) on both `mousedown` and `contextmenu` of the canvas and its `.canvas-wrap` container, added matching blur guards on Tracks timeline clip/automation `mousedown`, and prevented `#phraseRendersToggleBar` mouse clicks / `Space` keydown from retaining or leaking focus.
- **Verification:** `node --check ui/static/app.js` OK, `tests/test_studio_ui_api.py` (`75 passed`), and `tools/gate.py` 7/7 green.

### BUG-012: Dragging a fader, pan, send, or FX slider drops grip mid-drag after ~140 ms
- **Status:** fixed (2026-12-19)
- **Symptom:** Holding and dragging any slider/fader (`<input type="range">`) in Mixer or FX Rack spontaneously releases the drag after ~140 ms.
- **Root cause:** `flushNodeSave()` returned from the debounced `140 ms` autosave and called `renderAll({ preserveFocus: true })`, which skipped rebuilding `#voiceEditorBody` and `#nodeInspector` but STILL called `renderMixer()` (and `renderTracksLens()` / `renderComposerControls()`), wiping `innerHTML` and destroying the `<input type="range">` element right under the active mouse drag. Fixed by tracking `state.isDraggingControl` across `pointerdown`/`mousedown` on any `<input type="range">` (and checking `editingInMixer` / `editingInTracks` inside `renderAll({ preserveFocus: true })`), deferring DOM re-renders until `pointerup`/`mouseup`/`pointercancel`.
- **Verification:** `node --check ui/static/app.js` OK, `pytest -q tests` (`74 passed`), and `tools/gate.py` 7/7 green.

### BUG-011: Changing Seed in Composer mutated a single shared `#project.seed` node, turning every realization in the project `STALE`
- **Status:** fixed (2026-12-19)
- **Symptom:** Changing the Seed number in Composer to reroll one vocal or instrument take invalidated every other rendered realization in the entire project.
- **Root cause:** `build_starter_graph()` bound one global `#project.seed` node, `runRender()` passed that shared `seed_node_id` to every realization, and `#composerSeed` edited it globally. Removed `#project.seed` from `build_starter_graph()`, updated `StudioApp.command_render()` to allocate a private unnamed `Decimal` seed node per realization (reusing a take's own private seed node on identical repeats so `cache_hit` still works), decoupled Composer's `#composerSeed` + `🎲` reroll for fresh takes, and added a per-take `Seed` + `🎲` + `🏷` control directly in `#renderResultBar` so rerolling one clip marks ONLY that clip `↻ STALE`.
- **Verification:** Added `test_bug011_per_realization_private_seed_isolation` in `tests/test_studio_ui_api.py` (`74 passed`), `node --check ui/static/app.js` OK, `tools/gate.py` 7/7 green.

### BUG-010: Default instrument LoRA `stage2_turbo_super` (2B Turbo, CFG=1.0) hallucinates notes on sparse phrases and shifts piano down an octave (`38.8%` exact pitch vs. `94.7%` on `stage2_xl_super`)
- **Status:** fixed (2026-12-19)
- **Symptom:** Rendering new/sparse piano phrases (`Phrase 3`, `Phrase 4` in `/tmp/super-studio-demo4`) produced wrong notes and hallucinated piano chords across 6 seconds of trailing silence (`oct_fold=0.302`, `within_1_semitone=0.0`), while even `Evening Piano Motif` scored only `within_1_semitone=0.388` (`median_cents_err=1195c`).
- **Root cause:** `super-studio` defaulted instruments to 2B `stage2_turbo_super` (8 steps, `CFG=1.0`, `use_adg=False`), whereas `~/daw` v1 defaulted instruments to 4B `stage2_xl_super` (24 steps, `CFG=2.0`, `use_adg=True`, `shift=3.0`). Without CFG, 2B Turbo hallucinates notes to fill empty bars and frequently drops an octave; additionally, switching between 2B Turbo piano and 4B XL vocals forced a full 20–60s base-model VRAM reload every time. Switched default instrument adapter to `stage2_xl_super` in `engine/acestep_bridge.py`, `ui/server.py`, and `ui/static/app.js` (keeping `stage2_turbo_super` selectable for fast rough sketches), sharing the exact same warm `acestep-v15-xl-base` checkpoint with `stage5_fi_vocal_xl`.
- **Verification:** Live Intel Arc XPU A/B on `/tmp/super-studio-demo4`: `Evening Piano Motif` jumped from `within_1_semitone=38.8%` / `oct_fold=84.6%` (`stage2_turbo_super`) to **`within_1_semitone=94.7%` / `oct_fold=95.7%` / `median_cents_err=21c`** (`stage2_xl_super`, `7.1s` warm); `Phrase 4` jumped from `oct_fold=30.2%` + loud hallucinations in beats 4..15 to **`oct_fold=70.0%` + clean silence (`rms=0.004`) across all empty bars**; offline `pytest -q tests` (`73 passed`) + `tools/gate.py` 7/7 green.

### BUG-007: `AceStepEngine` sent paraphrased `SUPER_INSTRUMENT_INSTRUCTION` instead of exact LoRA training prompt, degrading piano pitch tracking
- **Status:** fixed (2026-12-19)
- **Symptom:** Rendering a new piano phrase (`Phrase 3` in `/tmp/super-studio-demo3`) via `stage2_turbo_super` yielded poor pitch tracking (`oct_fold=0.517`, `within_1_semitone=0.068`).
- **Root cause:** Both `engine/acestep_bridge.py` and `engine/__init__.py` had paraphrased `SUPER_INSTRUMENT_INSTRUCTION` instead of the exact training prompt (`"Perform ONLY the single target instrument or voice following the exact pitch and timing of the control guide:"`) used across all `stage2_turbo_super`/`stage2_xl_super`/`stage5_fi_vocal_xl` LoRAs, and starter `voice_piano` used a non-training caption lacking `"solo acoustic grand piano ... single instrument only"`. Unified `SUPER_INSTRUMENT_INSTRUCTION` in `engine/__init__.py` (imported by `engine/acestep_bridge.py`) and aligned starter `voice_piano`'s caption with the exact `piano_ac` training prompt.
- **Verification:** Added `test_bug007_exact_lora_training_instruction_and_starter_caption` in `tests/test_engine_bridge.py` (`73 passed`), `tools/gate.py` 7/7 green.

### BUG-008: Mixer strips exposed `Direct source` override and Composer auto-assigned channel sources, breaking Track-against-Mixer playback
- **Status:** fixed (2026-12-19)
- **Symptom:** Mixer strips still displayed a `Direct source` dropdown that allowed selecting non-audio nodes (`track`/`mix_board`), stopping live mix playback, while Composer auto-populated `source_node_id` on `ch_piano`/`ch_vocal` and topbar `Play Mix` ignored active Track routing.
- **Root cause:** `renderMixer()` still rendered `<details class="strip-override">`, `runRender()` passed `assign_channel_id`, and `WebAudioMixer.playAllChannels()` only read `ch.payload.source_node_id`. Removed `Direct source` from Mixer strips and `assign_channel_id` from Composer, and rewrote `WebAudioMixer` around `playTrackAgainstMixer(trackNode, boardNode)` so topbar `Play Mix` routes the active Track's clips (and nested Tracks) through matching `channel_key` Mixer strips, live FX, and dynamic Sends.
- **Verification:** Added `test_bug008_and_bug009_clean_mixer_and_live_automation_playback` in `tests/test_track_against_mixer.py` (`73 passed`), `node --check ui/static/app.js` OK, `tools/gate.py` 7/7 green.

### BUG-009: Track automation curves (`gain_db`/`pan`) were silent during live playback until offline `Render Track × Mixer`
- **Status:** fixed (2026-12-19)
- **Symptom:** Adding a `Fade In` (`gain_db`) automation curve on a Track produced no audible change during `Play (Space)` in Lens 3; user had to trigger offline `Render Track × Mixer` to hear it.
- **Root cause:** `TrackAudioPlayer.playTracks()` sent raw AudioBuffers directly to `ctx.destination`, ignoring `track.payload.automations` and Mixer routing. Unified Lens 3 `Play (Space)` and topbar `Play Mix` onto `WebAudioMixer.playTrackAgainstMixer()`, which flattens clips + nested/outer automations (`flattenTrackForPlayback`), computes dense per-channel and master automation curves (`buildAutomationCurveArray`), schedules them live via `AudioParam.setValueCurveAtTime` on dedicated `autoGain`/`autoPan` nodes (preserving live fader/pan interactivity), and drives both the Timeline playhead and Mixer level meters.
- **Verification:** `test_bug008_and_bug009_clean_mixer_and_live_automation_playback` (`73 passed`), `node --check ui/static/app.js` OK, `tools/gate.py` 7/7 green.

### BUG-003: Typing in `Instruments & Voices` caption field kicks focus out every ~200 ms
- **Status:** fixed (2026-12-19)
- **Symptom:** Typing into `#vEditCaption` lost cursor/focus on every debounced autosave.
- **Root cause:** `flushNodeSave()` called `applyServerState(res.state)` -> `renderAll()` -> `renderVoicesLens()`, which replaced `bodyEl.innerHTML` while the user was still focused inside `#voiceEditorBody`. Fixed by passing `{ preserveFocus: true }` from background debounced saves and skipping full innerHTML rebuilds for `#voiceEditorBody` and `#nodeInspector` whenever `document.activeElement` is inside them.
- **Verification:** `node --check ui/static/app.js` OK, `tests/test_studio_ui_api.py` (`65 passed`), and `tools/gate.py` green.

### BUG-004: Dragging notes in Composer piano roll grabs browser window selection & lacks snap/zoom/bars controls
- **Status:** fixed (2026-12-19)
- **Symptom:** Dragging a note triggered native browser text/page drag selection; piano roll also lacked snap resolution, zoom, bar-length editor, and in-key scale visual guidance.
- **Root cause:** `#pianoRollCanvas` lacked `e.preventDefault()`, `dragstart` blocking, and `user-select: none; touch-action: none`. Added drag prevention + CSS guards, restored crisp white/dark keyboard auditioning, in-key `#project.key` scale row highlighting, `Bars` (`1..32`), `Snap` (`1/16..1/2`), `Zoom` slider, pitch labels inside notes, and `Delete`/`Backspace` removal of the selected note.
- **Verification:** `node --check ui/static/app.js` OK, `tests/test_studio_ui_api.py` (`65 passed`), and `tools/gate.py` green.

### BUG-005: `#project.bpm` accepts invalid tiny BPM values (e.g. `10`), causing 96–288s garbage renders
- **Status:** fixed (2026-12-19)
- **Symptom:** Editing BPM allowed saving `10 BPM`, turning a 4-bar phrase into a 96-second drone where ACE-Step produced low-fidelity mush (`oct_fold=0.11`).
- **Root cause:** Neither `StudioApp.update_node()` nor `StudioRunner._resolve_bpm_and_key()` nor `#tagBpmInput` enforced a valid musical BPM range. Added `[30..260]` BPM validation on both the UI input and backend (`StudioApp` + `StudioRunner`).
- **Verification:** Added `test_bug005_and_bug006_bpm_guard_active_only_refresh_and_prune` in `tests/test_studio_ui_api.py` confirming `PUT /api/nodes/bpm` with `10` returns HTTP `400` (`65 passed`).

### BUG-006: `Refresh All Stale` blindly re-renders all unused/abandoned realizations after BPM change
- **Status:** fixed (2026-12-19)
- **Symptom:** Changing BPM and clicking Refresh All re-rendered 9 realizations (including 8 unreferenced old test takes) instead of only active nodes in use.
- **Root cause:** `recompute_all_stale()` refreshed every stale node in the graph regardless of reachability from active roots. Added `StudioRunner.compute_in_use_ids(graph)` (upstream from `#project.master`, `project.*` tags, and tracks marked `active`), `active_only=True` filtering on `POST /api/commands/recompute-all`, per-track `● Active / ○ Unused` toggle badges, and 1-click `POST /api/commands/prune-unused` (`🧹 Prune Unused`) cleanup.
- **Verification:** Added `test_bug005_and_bug006_bpm_guard_active_only_refresh_and_prune` in `tests/test_studio_ui_api.py` verifying `active_only: True` refreshes only the in-use take and `prune-unused` removes only the abandoned take (`65 passed`).

### BUG-001: Cryptic `TypeError` when clicking `Render ACE-Step` in Studio UI
- **Status:** fixed (2026-12-19)
- **Symptom:** Clicking `Render ACE-Step` failed with `TypeError: float() argument must be a string or a real number, not 'dict'`.
- **Root cause:** `core/kinds.py` and `core/graph.py` called `canonicalize_value()` (which wraps floats as `{"__type__": "decimal", "value": "..."}` for hashing) on stored `voice.default_params`, `mix_channel.fx`, `realization.metrics`, and `Derivation.params`, leaking internal hash-tag dicts into `RenderRequest.params` where `AceStepEngine.build_worker_job()` called `float(...)`. Fixed by adding `normalize_json_value()` in `core/hashing.py` (preserving native JSON numbers and auto-healing legacy saved `studio.json` files) while keeping `canonicalize_value()` strictly inside `canonical_json()` / `sha256_hex()`.
- **Verification:** Added `test_bug001_regression_voice_float_default_params_through_runner` in `tests/test_engine_bridge.py` (`53 passed`) and verified live end-to-end Intel Arc XPU render via `StudioApp.command_render(..., engine_id='acestep')` (`device='xpu'`, `gen_sec=11.3s`, `oct_fold=0.835`, `Effective free VRAM before VAE decode: 21.95 GB`).

### BUG-002: Pressing Spacebar in Composer does not preview the currently edited melody
- **Status:** fixed (2026-12-19)
- **Symptom:** While editing notes in the Composer piano roll, pressing Spacebar did not play back the edited melody and clicking/dragging notes gave no immediate pitch audition.
- **Root cause:** `ui/static/app.js` had no Spacebar transport shortcut and no zero-latency client-side phrase synthesizer for live piano-roll auditioning. Added `PhraseSynthPlayer` (sample-accurate WebAudio 3-harmonic synth synced to `#project.bpm` + animated cyan Piano Roll playhead), bound `Space` to toggle live melody playback in Composer (and mix playback in Mixer/Graph) whenever focus is outside text fields, added audible pitch audition on note add/vertical drag, and added a `▶ Play Melody (Space)` button.
- **Verification:** `node --check ui/static/app.js` passed cleanly, `tests/test_studio_ui_api.py` + full `pytest` suite (`53 passed`), and `tools/gate.py` (`7/7 PASS` + `--self-test`).

*(Fixed defects remain here with permanent IDs so commits, tests, and `JOURNAL.md` can cross-reference them.)*
