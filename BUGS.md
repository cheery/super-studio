# Defect Ledger (`BUGS.md`)

> Rule: Register every non-trivial defect with a permanent `BUG-NNN` ID **before** fixing it. A bug may only be marked `fixed` once `Root cause:` and `Verification:` cite concrete evidence (a test, gate, or verified check).

## Open

*(None — all reported defects fixed and verified.)*

## Fixed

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
