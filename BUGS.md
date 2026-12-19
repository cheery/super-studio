# Defect Ledger (`BUGS.md`)

> Rule: Register every non-trivial defect with a permanent `BUG-NNN` ID **before** fixing it. A bug may only be marked `fixed` once `Root cause:` and `Verification:` cite concrete evidence (a test, gate, or verified check).

## Open

*(None — all reported defects fixed and verified.)*

## Fixed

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
