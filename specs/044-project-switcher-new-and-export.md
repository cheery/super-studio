# SPEC-044 — UI Project Switcher, New Project Dialog & 1-Click Multi-Format Export (`WRK-051`)

- **Status:** Verified (shipped)
- **Work Card:** `WRK-051`
- **Owner Seams:** `engine/project_io.py`, `ui/server.py`, `ui/commands.py`, `ui/gesso/projects_modal.py`, `ui/gesso_app.py`, `ui/gesso/handlers_editors.py`, `ui/gesso/handlers_input.py`

## 1. Problem & Goal

Switching between songs in `~/super-studio-projects/`, creating a new project, or exporting a finished master (`WAV`, `MP3 320k`, per-channel `Stems`, or self-contained `.zip` bundle) currently requires restarting Super Studio from a terminal or running standalone scripts.

This spec defines:
1. A clean **Project Library & Recent Projects** discovery layer (`engine/project_io.py`) with safe slug/path validation.
2. **Zero-restart hot-swapping** of the active project on `StudioApp` (`switch_project()`) and `GessoStudioApp` (stopping live audio, clearing all per-project caches, updating project-local WASM synth & FX search roots, keeping warm GPU/XPU engine workers alive).
3. **Unified 4-Mode Export** (`wav`, `mp3`, `stems`, `zip`) callable via `CommandBus` (`project.export`), `StudioApp.command_export_project()`, and a 1-click Gesso **Export** modal.
4. Two uncluttered Gesso modals (`◫ Proj` Project Switcher + New Project dialog, and `⬇ Export` dialog) wired 100% through `CommandBus` (`project.open`, `project.new`, `project.export`).

## 2. Contracts & Invariants

### 2.1 Project Library Discovery & Recent History (`engine/project_io.py`)
- `default_projects_root() -> Path`: returns `$SUPER_STUDIO_PROJECTS_DIR` if set, else `~/super-studio-projects`.
- `recent_projects_file() -> Path`: returns `$SUPER_STUDIO_RECENT_FILE` if set, else `~/.config/super-studio/recent_projects.json` (overrideable in tests so tests never touch real user config).
- `list_projects(projects_root, *, current_dir=None, recent_file=None) -> list[dict[str, Any]]`:
  - Scans direct child folders of `projects_root` containing `studio.json`, merged with existing entries from `recent_projects.json` and `current_dir`.
  - Extracts lightweight summary fields per project: `path`, `dir_name`, `title`, `bpm`, `key`, `node_count`, `clip_count`, `mtime`, `is_current`, `is_recent`.
  - Orders `is_current` first, then recent entries by recency, then remaining discovered folders by `mtime` descending.
- `resolve_new_project_dir(name_or_path, projects_root) -> Path`:
  - If `name_or_path` is a bare name (no `/` or `~`), converts to a safe ASCII slug (normalizing `ä→a`, `ö→o`, `å→a`, spaces/symbols→`_`) under `projects_root`.
  - Rejects empty names, `.` / `..` segments, and targets that already contain `studio.json` (`FileExistsError`).
- `resolve_open_project_dir(path_or_name, projects_root) -> Path`:
  - Resolves explicit path OR direct child `<projects_root>/<name>` (or slug match); raises `FileNotFoundError` if directory or `studio.json` does not exist.

### 2.2 Safe Hot-Swap (`StudioApp.switch_project` & `GessoStudioApp`)
- `StudioApp.switch_project(target_dir, *, create_new=False, title="", bpm=None, key="", projects_root=None, recent_file=None) -> dict[str, Any]`:
  - **Fail-closed:** validates target path and loads/builds the new `ProvenanceGraph` BEFORE replacing `self.project_dir`, `self.graph_path`, `self.blob_store`, `self.runner.blob_store`, or `self.graph`. A failed open/create NEVER corrupts or discards the currently loaded project.
  - Updates `set_project_wasm_search_root(new_dir / "wasm")` and `set_project_wasm_fx_search_dir(new_dir / "wasm_fx")`.
  - Refreshes `wasm_synth` engine `search_roots` if registered so project-local bundled cartridges resolve immediately.
  - Keeps warm `stem_synth` / `finnish_svs` / `acestep` engine worker processes alive across switches.
  - Records the opened/created project in `recent_projects.json`.
- `GessoStudioApp._hook_project_switched()`:
  - **Guard:** `project.open` / `project.new` MUST refuse cleanly (raising `RuntimeError`) while `self.recorder.is_recording` or `self.render_busy` is active, preventing corrupted recordings or race conditions with background renders.
  - Stops playback (`_stop_playback()`), clears per-project caches (`_live_pcm_cache`, `_live_fx_cache`, `_wasm_preview_cache`, `_waveform_cache`, `_wasm_cart_cache`, `_wasm_fx_cart_cache`, `_anchor_cache_key`, `_hygiene_cache_ver`), clears loop selection / context menu / active drags / `CommandBus` undo/redo labels, re-selects the new project's focal node & active track/mixer, and refreshes the UI.

### 2.3 Unified 4-Mode Project Export (`engine/project_io.py` & `StudioApp.command_export_project`)
- `mode="wav"`: Renders active Track against Master Mixer (fallback: latest realization if Track has no clips), writes 48 kHz stereo WAV to `<project>/exports/<stem>_master.wav` (or custom `path`), returns `{mode, path, duration_sec, peak_dbfs, rms_db, source_node_id}`.
- `mode="mp3"`: Renders Master PCM, writes temporary WAV, encodes 320 kbps stereo MP3 via `ffmpeg -y -i <wav> -codec:a libmp3lame -b:a 320k <mp3>` to `<project>/exports/<stem>_master.mp3` (or custom `path`). Raises clear `RuntimeError` if `ffmpeg` is unavailable.
- `mode="stems"`: Renders each active routed channel of the Track (passing through its Mixer `mix_channel` FX + Gain + Pan + automation curves, honoring lane/channel mute & solo, plus unmapped routed channels if any) into `<project>/exports/<stem>_stems/<nn>_<channel_key>.wav`, returning `{mode, path, stem_files, count, duration_sec}`. Raises `ValueError` if Track has no active clips.
- `mode="zip"`: Runs `bundle_project(project_dir, graph, export_zip=True, zip_path=...)` (`SPEC-042`), returning `{mode, path, assets_copied, wasm_bundled, wasm_fx_bundled, warnings}`.
- Unknown `mode` raises `ValueError` (fail-closed).

### 2.4 CommandBus Verbs (`ui/commands.py`)
- `project.open <path_or_name>`
- `project.new <name_or_path> [title="..."] [bpm=120] [key="C major"]`
- `project.export [mode=wav|mp3|stems|zip] [track=<id>] [mixer=<id>] [path=<out>]`

### 2.5 Gesso Modals (`ui/gesso/projects_modal.py`)
- Topbar buttons (cleanly placed right of `● Rec`, keeping `live_render` overlay at `x >= 890` intact):
  - `btn_open_projects` (`◫ Proj`): opens Project Switcher & New Project modal (`show_projects_modal`).
    - Lists discovered/recent projects with title/folder/BPM/key/clip count, scrollable (`capture_wheel=True`), search filter input, 1-click `Open` per row, plus bottom **New Project** section (`Name/Folder`, `BPM`, `Key`, `✦ Create & Open`).
  - `btn_open_export` (`⬇ Export` / `⬇ Exp`): opens 1-Click Export modal (`show_export_modal`).
    - Shows active project name, active Track/Mixer summary, output folder (`exports/`), 4 clear 1-click action buttons (`⬇ Master WAV`, `⬇ MP3 320k`, `⬇ Stems Folder`, `⊞ Portable .zip`), and last export status/path readout.
- Zero tofu glyphs (`T02` — crisp geometric symbols `◫`, `⬇`, `⊞`, `✦`, `×` only).

## 3. Worked Examples (`POS` / `NEG`)

### POS-01: Hot-Swap Between Two Real Projects & WASM Root Switch
- Given Project A (`proj_a`, BPM `120`, local `proj_a/wasm/`) and Project B (`proj_b`, BPM `140`, local `proj_b/wasm/`), running `project.open <proj_b>` stops playback, switches `controller.project_dir` to `proj_b`, updates `set_project_wasm_search_root` to `proj_b/wasm`, loads `bpm=140`, clears stale caches, and adds `proj_b` to `recent_projects.json`.

### POS-02: Create New Project With Finnish Title, BPM & Key
- Running `project.new "Kesäinen Valssi" bpm=108 key="G major"` creates `<projects_root>/kesainen_valssi/studio.json` with `#project.title="Kesäinen Valssi"`, `#project.bpm=108`, `#project.key="G major"`, and hot-swaps straight into the new project.

### POS-03: 4-Mode Export (`wav`, `mp3`, `stems`, `zip`)
- On a multi-channel Track (`piano` + `bass`), running `project.export mode=wav`, `mode=mp3`, `mode=stems`, and `mode=zip` produces valid non-empty stereo WAV (`48 kHz`), valid 320 kbps MP3, two aligned per-channel stem WAVs (`01_piano.wav`, `02_bass.wav`), and a valid self-contained `.zip` bundle.

### POS-04: Gesso Modals Render Cleanly Headless & Switch/Export via Widget Clicks
- Clicking `btn_open_projects` renders the Project Switcher modal with discovered projects and clicking a project row hot-swaps; clicking `btn_open_export` renders the Export modal and clicking `btn_exp_wav` / `btn_exp_stems` exports and updates the status readout.

### NEG-01: Missing Project Open Fails Closed Without Corrupting Active Project
- Running `project.open /nonexistent/song` returns `ok=False`, leaves `controller.project_dir` and `controller.graph` completely untouched.

### NEG-02: Duplicate New Project Name or Path Traversal Rejected
- Running `project.new existing_song` or `project.new ../escape` returns `ok=False` without touching existing files or escaping `projects_root`.

### NEG-03: Hot-Swap Blocked During Active Recording or Async Render
- Calling `project.open` / `project.new` while `studio.render_busy` or `studio.recorder.is_recording` is True returns `ok=False` with a clear message and keeps the active project intact.

### NEG-04: Invalid Export Mode or Empty Track for Stems Rejected Cleanly
- Running `project.export mode=ogg` or `project.export mode=stems` on a track with zero clips returns `ok=False` with a clear error message.
