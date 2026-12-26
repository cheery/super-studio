# SPEC-076: Multi-Version Mix Variants & Batch Multi-File Export (`WRK-078`)

## Problem

Super Studio's Provenance DAG already decouples arrangements (`track`) from mixers (`mix_board`), so a single project can hold multiple mix versions (e.g. *Main* vs. *No Erhu / Instrumental*) or multiple songs/movements (e.g. a full album in one project). However, three friction points block practical multi-file output:

1. **Shared channel mutation:** Muting `ch_erhu` mutates `ch_erhu.payload["mute"]` globally across every `mix_board` that references `ch_erhu`, forcing users to duplicate channel strips just to make an instrumental/no-solo variant.
2. **Filename collisions:** `engine/project_io.py::export_project_outputs()` always writes `{project_slug}_master.{wav,mp3}`, overwriting earlier versions whenever a second `mix_board` or `track` is exported from the UI.
3. **Single-target Export UI:** The `⬇ Export Project` modal (`ui/gesso/projects_modal.py`) has no Track/Mixer selectors, no editable output filename, no persistent multi-version export list, and no one-click `Export All`.

## Invariants

1. **Zero `v1` Schema Drift:** `mix_board.muted_channel_ids` is optional and strictly omitted when empty; existing graphs hash identically.
2. **Headless Pure Core (`G06`):** Export stem resolution, variant discovery, and persistent target serialization live in pure-stdlib `core/export_targets.py` with zero `ui/`/`engine/`/`numpy` imports.
3. **Live vs. Offline Parity (`Trap T03`):** Per-board `muted_channel_ids` must silence the exact same channels in offline bounce (`engine/runner_mix.py`), per-channel stems (`engine/project_io.py`), and live Gesso playback (`ui/gesso/audio.py`).
4. **100% Backward-Compatible Single-Version Naming:** When a project has only 1 clip-bearing top-level `track` and 1 `mix_board` (and no custom `name`/`path`), `project.export` continues writing `exports/{project_slug}_master.{wav,mp3}` and `exports/{project_slug}_stems/`.
5. **1-Step Undo & Fail-Closed Validation:** `mixer.create_variant`, `mixer.board_mute`, `export.target_add`, `export.target_remove`, and `project.export_all` validate all node refs/modes fail-closed and mutate graph state atomically.

## Shared Seam Contracts

### 1. `mix_board.muted_channel_ids` (`core/kinds.py`)
- Optional `list[str]` of non-empty channel node IDs (deduplicated preserving order).
- Omitted from normalized payload when empty.
- Included in `extract_structural_refs("mix_board", payload)` and `rewrite_structural_refs("mix_board", payload, ...)`.
- Effective channel mute on board `B`: `bool(ch.payload.get("mute")) or (ch.id in set(B.payload.get("muted_channel_ids") or ()))`.
- In Mixer UI: clicking `M` on channel `cid` toggles `B.muted_channel_ids` when `cid` is shared across `>= 2` `mix_board`s (or already listed in `B.muted_channel_ids`), otherwise toggles `ch.mute` directly.

### 2. Pure-Stdlib Variant & Filename Resolution (`core/export_targets.py`)
- `slugify_export_name(raw: str) -> str`: ASCII-folds Finnish/Nordic characters (`ä->a`, `ö->o`, `å->a`), lowercases, collapses non-alphanumeric runs to `_`.
- `resolve_default_export_stem(graph, project_slug, *, track_id=None, mixer_id=None, custom_name=None) -> str`:
  - Explicit `custom_name` -> `slugify_export_name(custom_name)`.
  - Single top-level clip-bearing track & single mix_board -> `f"{project_slug}_master"`.
  - Multiple mix_boards on primary/single track -> primary board keeps `f"{project_slug}_master"`, variant boards get `f"{project_slug}__{board_slug}"`.
  - Multiple top-level clip-bearing tracks (excluding sub-tracks nested inside another track): each track gets `f"{track_slug}"` (or `f"{track_slug}__{board_slug}"` when paired with a non-primary mix_board).
- `discover_project_export_variants(graph, project_slug) -> list[ExportVariant]`:
  - Reads pinned targets from `project.export_targets` tag (`text` node with JSON array) when present & non-empty.
  - Otherwise auto-discovers clean `(label, track_id, mixer_id, stem, mode)` list across top-level clip-bearing tracks and mix_boards with guaranteed unique stems.

### 3. CommandBus Verbs
- `mixer.create_variant <board_id> [name="..."] [mute=ch_erhu|erhu,...]` -> creates a new `mix_board` cloning `channel_ids`, master params/FX, and `muted_channel_ids` (plus any `mute=` channels resolved by ID or `channel_key`).
- `mixer.board_mute <board_id> <channel_id_or_key> [on|off|toggle]` -> updates `board.muted_channel_ids`.
- `export.target_add [name="..."] [track=<tid>] [mixer=<mid>] [mode=wav|mp3|stems]` -> pins an explicit export target to `project.export_targets`.
- `export.target_remove <target_id_or_name>` -> removes a pinned export target.
- `export.target_list` -> lists pinned or auto-discovered export variants.
- `project.export [mode=wav|mp3|stems|zip] [track=<tid>] [mixer=<mid>] [name=<stem>] [path=<out>]` -> exports single variant using smart stem when `path` is omitted.
- `project.export_all [mode=wav|mp3|stems] [dir=<out_dir>]` -> batch-exports all resolved variants into `exports/` (or `dir`) with unique filenames, returning `{count, files, items}`.

## Worked Examples

### POS-01: Two Mix Variants in One Project (`tippukiviluolatekno` + `Ilman Erhua`)
- `mixer.create_variant mix_master name="Ilman Erhua" mute=erhu` creates `mix_board_00XX` sharing `ch_drums..ch_erhu` with `muted_channel_ids=["ch_erhu"]`.
- `ch_erhu.payload["mute"]` remains `False` on `mix_master`.
- `project.export_all mode=wav` writes BOTH:
  - `exports/tippukiviluolatekno_master.wav` (Erhu audible)
  - `exports/tippukiviluolatekno__ilman_erhua.wav` (Erhu completely silent, all other drums/bass/arps/cavern FX identical).

### POS-02: Multi-Track Album in One Project
- Project has `track_01` ("01 Hurja takaa-ajo") and `track_02` ("02 Hiljainen vyöhyke") plus nested `track_sub` inside `track_01`.
- `discover_project_export_variants()` includes `track_01` and `track_02`, excludes nested-only `track_sub`.
- `project.export_all mode=wav` writes `exports/01_hurja_takaa_ajo.wav` and `exports/02_hiljainen_vyohyke.wav`.

### NEG-01: Fail-Closed Invalid Variant / Target Arguments
- `mixer.create_variant phrase_piano` -> error (`Expected mix_board`).
- `mixer.board_mute mix_master nonexistent_ch on` -> error (`Channel not found on board`).
- `export.target_add track=missing_track` -> error (`Unknown node`).
- `project.export_all mode=zip` -> error (`Unsupported batch export mode: expected wav, mp3, or stems`).
