# Spec 004: 3-Lens Studio UI, REST API & WebAudio Mixer FX Rack (`ui/`)
- **Status:** approved (`WRK-004`)

## Problem & Scope

In `~/daw` v1, a single crowded timeline/tracklist view hid provenance, lost unsaved piano-roll notes on track click, and had no mixer FX architecture. Super Studio separates the workflow into **three focused lenses** backed by our pure-Python `core/` Provenance DAG and `engine/` `StudioRunner`:
1. **Composer & Lyrics Canvas** *(primary view — no tracklist clutter)*: interactive piano roll + live Finnish syllabifier/IPA/overflow guard + 1-click `detect_key` + instant Guide preview & ACE-Step render.
2. **Provenance & Recipe Graph**: visual topological DAG showing Source, Derived (immutable), and Thawed nodes, Named DAG Tags (`#project.bpm`, `#project.key`), `STALE` propagation, and 1-click `Thaw`, `Detach Origin`, `Fork Voice`, and `Bind Tag`.
3. **Mixer + Bottom Horizontal FX Rack**: uncluttered vertical Channel Strips (Gain, Pan, M/S, Take selector, live Meter) paired with ONE horizontal bottom WebAudio DSP FX Rack (`HPF -> 3-Band EQ -> Compressor -> Room`) for the selected channel.

**Scope:**
- `ui/server.py`: Zero-dependency Python stdlib `ThreadingHTTPServer` + `StudioApp` controller exposing clean JSON REST endpoints over `ProvenanceGraph`, `AudioBlobStore`, and `StudioRunner` with atomic auto-save on every mutation.
- `ui/static/{index.html,styles.css,app.js}`: Clean dark-studio 3-lens web app with debounced zero-loss auto-save, Undo/Redo, SVG/HTML DAG viewer, and real live WebAudio multi-channel playback + FX DSP rack.
- `ui/__init__.py` & `ui/__main__.py`: Run locally via `python3 -m ui --port 8787`.

**Explicit Non-Goals:** External JS build/bundler pipelines (React/Vite/Webpack), VST3 hosting, multi-user cloud auth, or modifying `core/` purity (`G06-core-boundary` stays strictly stdlib).

## Contracts & Invariants

- **UI-1 (Zero Silent Data Loss):** Every mutating API call immediately persists `ProvenanceGraph` atomically (`save_json`), and the frontend flushes pending debounced edits (`flushPendingEdits()`) before switching phrases, lenses, or triggering Undo/Redo/Render.
- **UI-2 (Immutability Honored Across HTTP Boundary):** `PUT /api/nodes/<id>` on a derived node returns HTTP `409 Conflict` with `{error, code: "IMMUTABLE_NODE", hint: "thaw"}` rather than corrupting provenance; `POST /api/nodes/<id>/thaw` creates the editable copy cleanly.
- **UI-3 (Non-Semantic Layout Edits Never Cause Staleness):** `PATCH /api/nodes/<id>/metadata` updates canvas `(x, y)` coordinates without altering `content_hash` or flipping `is_stale`.
- **UI-4 (Live Pre-Render Finnish Guard):** `POST /api/analyze/finnish` returns exact syllables, IPA, and `align_lyrics_to_notes` status (`exact | melisma_ok | overflow_warning | empty`) in `< 5 ms`.
- **UI-5 (Live WebAudio Mixer Chain):** Channel strip parameters (`gain_db`, `pan`, `mute`, `solo`, `fx: [hpf, eq3, comp, room]`) map 1:1 to real WebAudio nodes (`BiquadFilterNode`, `DynamicsCompressorNode`, `ConvolverNode`, `StereoPannerNode`, `GainNode`) and persist back to canonical `mix_channel` DAG nodes.

## Worked Examples (Graduate Directly into `tests/test_studio_ui_api.py`)

- **POS-01 (Starter Session + Auto-Save + Undo/Redo):**
  Boot `StudioApp(tmp_path)` -> `GET /api/state` returns starter nodes (`project.bpm=120`, `project.key="C# major"`, piano + vocal phrases, voices, mix channels). `PUT /api/nodes/bpm` to `126` -> persists to `studio.json`, `can_undo == True`; `POST /api/undo` restores `120`.
- **POS-02 (Detect Key -> Derived Tag + Render Guide + Idempotent Cache Hit):**
  `POST /api/commands/detect-key` on `phrase_piano` with `bind_project_key=True` -> creates immutable derived `text` node `"C# major"` and binds `project.key`. `POST /api/commands/render` with `engine_id="guide_synth"` -> creates immutable `Realization` + serves real WAV bytes at `GET /api/audio/<sha>.wav`; second identical render returns `cache_hit == True`.
- **POS-03 (Immutability 409 + Thaw + Edit + Detach Origin + Metadata No-Stale):**
  `PUT /api/nodes/<derived_id>` returns `409 IMMUTABLE_NODE`. `POST /api/nodes/<derived_id>/thaw` returns editable copy -> `PUT` succeeds -> `POST /api/nodes/<copy_id>/detach-thaw` clears `origin` to `None`. `PATCH /api/nodes/<phrase_id>/metadata` with `{"x": 320, "y": 140}` leaves all downstream realizations `is_stale == False`.
- **POS-04 (Live Finnish Analyzer Endpoint):**
  `POST /api/analyze/finnish` with `"Katkarapukonsertto"` + 2 notes -> returns `status == "overflow_warning"`, 7 syllables, IPA `"kɑtkɑrɑpukonsertːo"`, and non-empty warning.
- **NEG-01 (Vocal Render With Empty Lyrics Returns 400):**
  `POST /api/commands/render` for vocal voice + empty-lyrics phrase returns HTTP `400` (`EMPTY_LYRICS`) without writing any audio blob.
- **NEG-02 (Dangling Tag Bind Returns 404):**
  `POST /api/tags` with `node_id="nonexistent"` returns HTTP `404` (`MISSING_NODE`).

## Blind Spots

- Automated HTTP API tests and `node --check ui/static/app.js` verify server logic, contracts, persistence, and JS syntax, but cannot observe live browser rendering, canvas drag ergonomics, or WebAudio speaker output — interactive browser check by the human composer remains essential.
