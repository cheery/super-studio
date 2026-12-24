# SPEC-058: 1-Click Quick Sketch (`✦ Sketch`) & Live Project Rename (`project.rename`) (`WRK-065`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-065`
- **Owner:** Super Studio Engine / CommandBus / Gesso UI
- **Invariants:** Fail-closed folder rename (never overwrites an existing project directory), zero silent data loss, uniform `layer=10` modal widgets (`BUG-064`), zero `v1` golden-fixture drift.

---

## 1. Problem & Goal

Musicians often want to open Super Studio and jam immediately without naming a song up front. Previously, `project.new` required an explicit name and there was no in-app `project.rename` flow once a sketch evolved into a real composition.

This spec adds:
1. **1-click Quick Sketch (`project.sketch` / `✦ Sketch`):** creates and switches into the next collision-free dated scratchpad project (`luonnos_YYYY-MM-DD_01`, `_02`, …) with zero typing.
2. **Live Project Rename (`project.rename <new_name>` / inline `✎ Rename` in `Proj`):** atomically updates `#project.title`, renames the project folder safely inside its parent directory, refreshes `AudioBlobStore`/WASM search roots/recent history, and fails closed on name collisions or active recordings/renders.

---

## 2. Contract

- **`engine/project_io.py`:**
  - `next_sketch_project_name(projects_root=None, *, prefix="luonnos", today=None) -> tuple[str, str]` returns `(dir_slug, display_title)` skipping any existing folders on disk.
  - `resolve_rename_project_dir(current_dir, new_name) -> tuple[Path, str]` validates `new_name`, slugifies it inside `current_dir.parent`, and raises `FileExistsError` if another folder already exists at the target path (allowing same-folder title-only updates cleanly).
  - `replace_recent_project(old_dir, new_dir, *, recent_file=None)` updates `recent_projects.json` in place without leaving dead entries.
- **`ui/server.py::StudioController.rename_project(new_name, *, title="", recent_file=None)`:**
  - Updates/creates `#project.title` text node and saves `studio.json`, atomically renames `self.project_dir` when the folder slug changes, updates `graph_path`, `blob_store`, `runner.blob_store`, project-local WASM/FX search roots, disk signature, and recent history.
- **`ui/commands.py`:**
  - `project.sketch [bpm=120] [key="C major"] [prefix=luonnos]`
  - `project.rename <new_name> [title=...]` (both guarded by `before_project_switch` and firing `on_project_switched`).
- **`ui/gesso/projects_modal.py`:**
  - Inline `proj_rename_in` + `btn_proj_rename` (`✎ Rename`) on the Current Project header row (`layer=10`).
  - 1-click `btn_proj_sketch` (`✦ Sketch`) next to the search bar (`layer=10`).

---

## 3. Worked Examples (`POS` / `NEG`)

- **POS-01 (Quick Sketch Collision-Free Sequencing):** Calling `project.sketch` twice on the same date creates `luonnos_YYYY-MM-DD_01` and `luonnos_YYYY-MM-DD_02` inside `SUPER_STUDIO_PROJECTS_DIR`, switching cleanly into each with valid `studio.json` and `#project.title`.
- **POS-02 (Live Project Rename Preserves Blobs & Updates Recents):** Renaming `luonnos_2026-12-24_01` via `project.rename "Kesäinen Valssi"` moves the folder to `kesainen_valssi`, preserves all rendered audio blobs & nodes intact, updates `#project.title == "Kesäinen Valssi"`, and replaces the old path in `recent_projects.json`.
- **NEG-01 (Collision & Invalid Name Fail-Closed):** Calling `project.rename` with an empty name, `"../evil"`, or the name of an already-existing project fails cleanly with an error while keeping the original project directory and state untouched.
