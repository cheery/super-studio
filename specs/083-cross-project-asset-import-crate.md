# SPEC-083 · Cross-Project Asset Crate & Provenance-Tagged Import (`WRK-090`)

## Contract

1. **Read-Only Discovery (`list_project_assets` / `project.inspect`):**
   - Resolves any valid project folder (slug under `default_projects_root()` or absolute path) without modifying or opening it as the active project.
   - Lists user-relevant importable nodes across `phrase`, `voice`, `realization`, `fx_chain`, `curve`, and `text` with human-readable summaries (bar/note counts, engine/cartridge IDs, WAV duration, FX count).
2. **Self-Contained Copy with 1-Step Undo (`import_node_from_project` / `project.import`):**
   - Copies the chosen node into the active `ProvenanceGraph` as an independent, immediately editable node (or playable `realization` take) inside **one atomic Undo snapshot**.
   - Automatically copies any referenced external/project-local files (`audio_path`, `timbre_ref`, `sampler.source_audio_path`, `tuning.scl_path`) into the target project's `audio/` or `assets/` folder (content-addressed / collision-free) and rewrites paths to be self-contained inside the target project.
   - For `phrase` nodes with `phrase.automations`, clones each referenced private `curve` node with fresh IDs and rewrites `curve_node_id`.
   - For derived `realization` takes (`audio.render.*`), automatically pulls BOTH its companion `phrase` (+ private automation curves) AND its companion `voice` (+ timbre/sampler/`.scl` assets + optional external `lyrics` node, all deduplicated if already imported from the same project) inside the **same single 1-step Undo**, and wires a live recomputable `Derivation` in the target graph (starting fresh with its copied WAV immediately playable, and turning `STALE` / recomputable via `StudioRunner.recompute_node()` whenever the imported phrase, voice, or `#project.bpm`/`#project.key` changes).
   - Stamps canonical provenance metadata on every imported node:
     `node.metadata["imported_from"] = {"project": <dir_name>, "project_name": <display_name>, "node_id": <src_id>, "node_name": <src_name>}`
     with zero `v1` content-hash drift for untouched existing nodes.
3. **Visible Origin Tag (`↖ <project>`):**
   - DAG Outliner rows display a compact `↖ <project>` tag when `metadata["imported_from"]` is present.
   - DAG Canvas cards display a `↖ <project>` badge and `FROM` provenance metric.
   - `Projects` modal (`ui/gesso/projects_modal.py`) offers a 1-click **`↓ Pull`** button on every non-active project opening the searchable, filterable Asset Crate (`All | ♪ Phr | ◈ Voi | ◎ Take | ƒ FX | ∿ Crv`) with 1-click **`▶` / `■` live pre-pull audio audition** (`render_import_asset_preview` for Phrases, Voices, WAV Takes, and FX Chains — zero mutation of source or target graphs), live **`✓ Pulled` / `✓ ×N` already-imported indicators + 2-click `+ Again?` duplicate-pull guard**, and multi-pull support (`+ Pull`), plus Node Inspector `↖ From: <project> · <node>` display.
4. **Seed / Source Project Flag (`#project.seed` / `project.set_seed`):**
   - Projects that act as reusable starter kits, soundbanks, or building-block sources (not standalone album songs) can be marked via canonical text tag `#project.seed` (`"true"` when checked, `""` when unchecked — zero `v1` hash drift).
   - `project.set_seed [true|false|toggle]` toggles `#project.seed` with 1-step Undo.
   - Song Info (`¶`) modal exposes `[✓] Seed / Source project (not an album song — excluded from catalog)` directly below Notes.
   - `engine/project_io.py::list_projects()` exposes `is_seed: bool`; `Projects` modal renders a teal `✦SEED` badge on seed rows and an `All | ♪ Songs | ✦ Seeds` filter button next to `★`.
   - `tools/album_status.py` categorizes `#project.seed` projects as `seed_source` (excluded from `uncollected` album candidates, reported under `seed_sources` / `--all`).

## Worked Examples

- **POS-01:** `project.import noir_bossa_demo phrase_0024` copies `Motif 1` into the active project with `metadata["imported_from"]["project"] == "noir_bossa_demo"`, `is_editable == True`, and 1-step Undo removes the imported phrase cleanly.
- **POS-02:** `project.import noir_bossa_demo realization_0031` copies the source WAV into `<target>/audio/`, creates a playable `realization` node pointing to the local copy with `imported_from`, and leaves the source project untouched.
- **POS-03:** `project.set_seed true` on a starter kit with clips marks `is_seed=True` in `list_projects()` and moves it out of `uncollected` into `seed_sources` in `tools/album_status.py`.
- **NEG-01:** `project.import nonexistent_proj phrase_0001` or importing a missing `node_id` fails closed with `FileNotFoundError` / `KeyError` without mutating the target graph.
