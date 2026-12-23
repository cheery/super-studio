# SPEC-042: Project Format Compatibility, Schema Migration, Golden Fixtures & Self-Contained Project Bundle (`WRK-034`)

**Status:** Verified (shipped)

## 1. Problem & Goal

Super Studio already has 20+ real songs living in `studio.json` + `audio/` folders (`winter_album/*`, `boogie_woogie`, `kesy_kissa`, `kelkun_full`, `musiikki_elaa`, `kokeilu3_kaleidoskooppi`, `skies_symphonic`, `test`, `test2`). Auditing those real projects exposed four concrete longevity risks:

1. **No structured schema migration pipeline:** `ProvenanceGraph.from_dict()` (`core/graph.py`) currently ignores `schema_version` completely (silently accepting unknown future versions and having no registered hook to upgrade older versions).
2. **Unpinned canonical hashes:** Any future normalization tweak in `core/kinds.py` could silently alter `content_hash` for existing `v1` nodes, marking every historical rendered take in every old song `STALE`.
3. **Machine-bound absolute paths:** 12 of 20 real projects store absolute `reference_audio_path` paths like `/home/henri/super-studio/models/voices/fi_alto_pop.flac` or `/home/henri/super-studio-projects/test/audio/<sha>.wav`, and `engine/runner.py::_resolve_reference_audio()` never resolves relative paths against `project_dir`. Moving or sharing a project folder breaks voice cloning.
4. **Global-only WASM cartridge lookup:** Projects referencing WASM synths (`gestate_marimba_v1`, `gestate_drums_v1`, custom `.sswasm.zip`) or WASM FX (`gestate_shimmer_reverb_v1`, `gestate_spring_tank_v1`) rely solely on global `models/{wasm,wasm_fx}/` directories. Updating or removing a global cartridge alters or breaks older songs.

**Goal:** Guarantee that every existing `v1` project keeps opening cleanly, hash-identically, and portably forever — via:
1. A **pure zero-dep `schema_version` migration registry** inside `core/graph.py` (`G06-core-boundary` clean).
2. **Frozen `v1` golden project fixtures** under `tests/fixtures/projects/` with pinned expected canonical `content_hash`es checked on every `pytest` run.
3. **Project-local asset & WASM precedence** (`project/assets/`, `project/wasm/`, `project/wasm_fx/`) resolved before global library directories.
4. A **1-click / CLI `project.bundle` (alias `project.freeze`)** command + standalone script (`tools/bundle_project.py`) that makes any project 100% self-contained (copying referenced audio clips into `project/assets/`, used WASM synth cartridges into `project/wasm/<id>/`, used WASM FX cartridges into `project/wasm_fx/<id>/`, rewriting `reference_audio_path` to portable relative paths, and writing a `bundle_manifest.json` summary) with optional zip export (`--zip` / `zip=true`) and zero loss of provenance.

---

## 2. Core Contract (`core/graph.py` — Pure Stdlib, `G06` Clean)

### 2.1 Schema Version & Migration Hook
- `SCHEMA_VERSION = "super-studio-dag-v1"` remains the current canonical schema version.
- Add pure, deterministic `migrate_graph_dict(data: Mapping[str, Any], *, migrations: Mapping[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] | None = None) -> tuple[dict[str, Any], list[str]]`:
  - Legacy `data` missing `"schema_version"` is normalized cleanly to `"super-studio-dag-v1"` (recorded in `applied` as `"legacy->super-studio-dag-v1"`).
  - Follows registered step-by-step migrations `(from_ver -> (to_ver, fn))` with a cycle guard (max 32 hops) until `cur_ver == SCHEMA_VERSION`.
  - Raises `SchemaVersionError` (subclass of `GraphError` / `ValueError`) if `schema_version` is unknown / newer than `SCHEMA_VERSION` with no migration path — never silently corrupts a future project file!
  - `ProvenanceGraph.from_dict(data, *, registry=None, migrations=None)` runs `migrate_graph_dict` before validating nodes & tags and exposes `graph.migration_history: tuple[str, ...]` (empty tuple for native `v1` files).

### 2.2 Backward-Compatible Hash Stability Invariant
- Frozen `v1` fixtures in `tests/fixtures/projects/` pin exact `content_hash` values for every canonical node kind (`phrase`, `voice`, `track`, `score`, `mix_board`, `mix_channel`, `fx_chain`, `curve`, `scalar`/`decimal`, `text`, `realization`) plus derived recipes (`phrase.chords`, `phrase.arrange`, `score.to_track`, `audio.render.*`).
- Any test failure on a frozen `v1` fixture's `content_hash` signals an unintended breaking schema change that MUST either be fixed to preserve legacy hash compatibility or accompanied by an explicit migration.

---

## 3. Project-Local Resolution & Self-Contained Bundle (`engine/bundle.py`, `engine/runner.py`, `engine/wasm_cartridge.py`, `engine/wasm_fx.py`, `ui/server.py`, `ui/commands.py`)

### 3.1 Portable Asset & WASM Search Precedence
1. **`reference_audio_path` resolution (`engine/runner.py::_resolve_reference_audio`)**:
   - Given `ref_raw` on a `voice` node and `project_dir = self.blob_store.root.parent`:
     1. If `Path(ref_raw)` is **relative** (e.g. `assets/<sha12>_fi_alto_pop.flac` or `audio/<sha>.wav`), check `(project_dir / ref_raw).resolve()` FIRST!
     2. If `Path(ref_raw)` is absolute and exists on disk, return it.
     3. **Moved-project fallback:** If an absolute path no longer exists (e.g. opened on a different machine/user), check `project_dir / "assets" / Path(ref_raw).name` and `project_dir / "audio" / Path(ref_raw).name` before returning `None`!
2. **Project-local WASM synth & FX search precedence**:
   - `StudioApp(project_dir)` wires `project_dir / "wasm"` as the **first** search root on `WasmSynthEngine` (before `models/wasm/`).
   - `StudioRunner` and `engine/mixer_dsp.py` support project-scoped WASM FX search dirs (`project_dir / "wasm_fx"` BEFORE `models/wasm_fx/`) via a clean thread-local / runner-managed context (`push_project_wasm_fx_dir` / `search_dirs`), so opening a bundled project immediately uses its frozen `project/wasm_fx/` cartridges in BOTH live playback and offline bounce!

### 3.2 `bundle_project(project_dir, graph, ...)` (`engine/bundle.py`)
Given an open project (`project_dir`, `graph`):
1. **External & absolute `reference_audio_path` clips** (on `voice.payload["reference_audio_path"]` and `voice.payload["default_params"]["reference_audio_path"]`):
   - If the path points inside `project_dir / "audio"` already, rewrite it to clean POSIX relative `"audio/<filename>"` (no duplicate copy!).
   - Otherwise, copy the audio file into `project_dir / "assets" / f"{sha256[:12]}_{safe_basename}"` (content-addressed deduplication!) and rewrite the voice payload to POSIX relative `"assets/<sha12>_<safe_basename>"`.
   - **Important:** Updating `voice.payload["reference_audio_path"]` is done via `graph.update_node()` (Undo-safe!) — AND if the file's bytes are identical, note whether the hash changes or stays deterministic; in fact, rewriting `reference_audio_path` updates the voice cleanly and is idempotent on repeated `project.bundle` runs (`second run = 0 changes!`).
2. **Used WASM Synth Cartridges**:
   - Scan all `voice` nodes where `engine_id == "wasm_synth"`; collect cartridge IDs from both `payload["model_ref"]` and `default_params["cartridge_id"]`.
   - Resolve each cartridge (project-local first, then global `models/wasm/`), validate via `load_cartridge()`, and copy its directory cleanly into `project_dir / "wasm" / <cartridge_id>/` (skipping if already present with identical `wasm_sha256` + `manifest_sha256`).
3. **Used WASM FX Cartridges**:
   - Scan all `fx_chain` nodes for `modules` with `type == "wasm_fx"` and non-empty `cartridge_id`.
   - Resolve each FX cartridge (project-local first, then global `models/wasm_fx/`), validate via `load_fx_cartridge()`, and copy its directory cleanly into `project_dir / "wasm_fx" / <cartridge_id>/` (skipping if identical SHA-256 already present).
4. **Bundle Manifest & Optional Portable `.zip`**:
   - Write `project_dir / "bundle_manifest.json"` recording `schema_version`, `bundled_at`, `assets` (relative path + sha256), `wasm_synths` (id + sha256), `wasm_fx` (id + sha256), `audio_blobs_count`, and any `warnings` (e.g. a missing external file that could not be found on disk).
   - When `export_zip=True` (or `zip=path.zip`), write a clean portable `.zip` archive of the self-contained project (`studio.json`, `bundle_manifest.json`, `audio/`, `assets/`, `wasm/`, `wasm_fx/` — excluding transient `recordings/` or `.tmp` files).

### 3.3 CommandBus, CLI & UI Surfaces
- **`CommandBus` (`ui/commands.py`)**:
  - `project.bundle [zip=true|path.zip]` (alias `project.freeze`) — bundles the active project in place, saves `studio.json`, returns structured summary (`assets_copied`, `paths_relativized`, `wasm_bundled`, `wasm_fx_bundled`, `zip_path`, `warnings`).
  - `project.check` — read-only health/portability audit of the active project (reports schema version, missing audio blobs, unbundled external `reference_audio_path`s, unbundled WASM synth/FX cartridges, and broken links).
- **Standalone CLI (`tools/bundle_project.py`)**:
  - `python3 tools/bundle_project.py <project_dir> [--check] [--zip [out.zip]]` — lets Henri check or freeze any project (or batch-check all projects under `~/super-studio-projects`) straight from the terminal!
- **Desktop UI (`ui/gesso_app.py`)**:
  - Clean `Bundle` action inside the Topbar / Command bar (keeping the UI uncluttered — no extra permanent toolbar bloat; accessible via Command bar `project.bundle` / `project.check` AND a compact `Bundle` button inside the existing `?` / Help / Project menu or Outliner footer!). Let's place a compact `📦`/`Bundle` button cleanly in the DAG Outliner footer (or Project/Tools strip — using DejaVuSans-safe label `⊞ Bundle`!) so it's 1-click by mouse without crowding the topbar!

---

## 4. Worked Examples (POS / NEG)

### POS-01: Legacy / Migrated Schema Upgrade (`core/graph.py`)
- **Input:** A JSON dict with `"schema_version": "super-studio-dag-v0"` and a registered test migration `v0 -> v1` that renames legacy key `"tempo"` on scalar payload to `"value"`.
- **Result:** `ProvenanceGraph.from_dict(raw, migrations=...)` returns a valid `v1` graph with `graph.migration_history == ("super-studio-dag-v0->super-studio-dag-v1",)`.
- **Input 2:** A JSON dict missing `"schema_version"` entirely (early pre-tag dump).
- **Result:** Loads cleanly as `v1` with `migration_history == ("legacy->super-studio-dag-v1",)`.

### NEG-01: Unknown Future Schema Version Rejected Cleanly
- **Input:** A JSON dict with `"schema_version": "super-studio-dag-v99"`.
- **Result:** Raises `SchemaVersionError("Unsupported project schema_version `super-studio-dag-v99` (current: `super-studio-dag-v1`)")` instead of silently dropping unknown fields or crashing with an opaque `KeyError`.

### POS-02: Frozen `v1` Golden Fixtures Hash-Stability Check
- **Input:** 3 frozen `v1` golden fixtures under `tests/fixtures/projects/`:
  1. `v1_classic_vocal_mix/studio.json` (`phrase`, `voice` with `reference_audio_path`, `track`, `mix_board`, `mix_channel`, `fx_chain`, `curve`, `realization`).
  2. `v1_score_and_lab/studio.json` (`score` Partituuri, `phrase.arrange` `ƒ Lab` with stacked `fx`, `rhythm_grid` + `mask_phrase_id` metadata, `score.to_track` derived track, `track.markers`).
  3. `v1_wasm_and_fx/studio.json` (`wasm_synth` voices with both `model_ref` and `default_params.cartridge_id`, `wasm_fx` modules in `fx_chain`, nested tracks).
- **Result:** Every fixture loads via `ProvenanceGraph.load_json()`, passes `validate_acyclic()`, matches its pinned expected `content_hash` manifest 100%, and opens cleanly in `StudioApp`.

### POS-03: Self-Contained Bundle Survives Folder Move & Missing External Paths
- **Input:** A project referencing an external `/tmp/ext_voice_ref.wav` plus `gestate_marimba_v1` (WASM synth) and `gestate_shimmer_reverb_v1` (WASM FX).
- **Action:** Run `project.bundle`, then **delete** `/tmp/ext_voice_ref.wav` and move the project directory to a brand-new path `/tmp/moved_project/`.
- **Result:**
  - `voice.payload["reference_audio_path"] == "assets/<sha12>_ext_voice_ref.wav"`.
  - `_resolve_reference_audio()` resolves cleanly to `/tmp/moved_project/assets/<sha12>_ext_voice_ref.wav`.
  - `moved_project/wasm/gestate_marimba_v1/synth.wasm` and `moved_project/wasm_fx/gestate_shimmer_reverb_v1/fx.wasm` resolve with project-local priority (`search_roots` / `search_dirs`) even when global `models/wasm` is pointed at an empty temp dir!
  - Running `project.bundle` a second time is a 100% idempotent no-op (`assets_copied == 0`, `paths_relativized == 0`).

### NEG-02: Missing External Reference File During Bundle
- **Input:** A project whose `voice` references `/nonexistent/gone.wav`.
- **Result:** `project.bundle` does NOT crash or erase the path; it bundles all other valid assets/cartridges cleanly and reports a clear warning in `result["warnings"]` and `bundle_manifest.json`.
