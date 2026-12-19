# Spec 003: Named DAG Tags, Pluggable `AudioEngine` Protocol & ACE-Step Bridge
- **Status:** approved (`WRK-003`)

## Problem & Scope

Now that `core/` provides an extensible immutable-derivation DAG (`WRK-001`) and `engine/finnish.py` provides Finnish syllabification, IPA G2P, and key detection (`WRK-002`), two seams are needed before building the 3-lens Studio UI (`WRK-004`):
1. **Project settings live inside the DAG via Named Tags:** Rather than maintaining parallel mutable "project settings" fields outside the graph, named tags (e.g. `project.bpm -> Decimal node`, `project.key -> Text node`, `project.master -> MixChain node`) point directly to canonical DAG nodes — including immutable derived nodes (like `detect_key`'s output)!
2. **Swappable `AudioEngine` + ACE-Step Stage 5 / Turbo Bridge:** Super Studio must render real Finnish vocals and instruments today using `henrituhola/super-studio-loras` (`stage5_fi_vocal_xl`, `stage2_turbo_super`, `stage2_xl_super`) while keeping a clean `AudioEngine` protocol so January's lightweight SVS/SVC (`WRK-006`) and Stem Synth (`WRK-007`) drop in without touching `core/` or `ui/`.

**Scope:**
- `core/graph.py`: Undoable, JSON-persisted **Named DAG Tags** (`bind_tag`, `unbind_tag`, `resolve_tag`, `get_tag_node`, `list_tags`, `tags_for_node`).
- `engine/store.py`: Content-addressed `AudioBlobStore` (`<root>/<sha256>.wav`, atomic writes).
- `engine/protocol.py`: `RenderRequest`, `RenderResult`, `AudioEngine` Protocol, and instant offline `GuideSynthEngine`.
- `engine/acestep_bridge.py` + `engine/acestep_worker.py`: `AceStepEngine` wrapping `engine/registry.py`, `engine/lora_utils.py`, `engine/guide_synth.py`, `engine/finnish.py`, and Intel Arc XPU persistent subprocess worker with single-GPU lock (`T06`).
- `engine/runner.py`: `StudioRunner` orchestrating DAG-driven commands (`detect_and_derive_key`, `render_realization`) with tag resolution and pre-GPU idempotent cache hits.

**Explicit Non-Goals:** Browser UI / HTTP server (`WRK-004`), Modal training (`WRK-005..007`), or running concurrent 4B XL renders on 28 GB Arc XPU.

## Contracts & Invariants

- **TAG-1 (Strict Tag Referential Integrity):** `bind_tag(tag_name, node_id)` validates `tag_name` is non-empty and `node_id` exists (`MissingNodeError`). Rebinding an existing tag atomically updates its target and pushes an undo step; binding the same `(tag, node_id)` is an idempotent no-op.
- **TAG-2 (Undo/Redo & Serialization):** `undo()`/`redo()` and `save_json()`/`load_json()` preserve exact tag bindings; loading a JSON file with a tag pointing to a nonexistent node raises `MissingNodeError`.
- **ENG-1 (Trap Enforcement in `AceStepEngine`):**
  - **T01:** For vocal requests (`role == "vocal"`) without an explicit bracketed section tag (`[Chorus]`, `[Spoken Word]`, etc.), automatically prepend `[Chorus]\n` using the resolved adapter's `default_tag`.
  - **T03:** Non-vocal voices (`role == "instrument"`) resolve instrument adapters (`stage2_turbo_super` / `stage2_xl_super`) and NEVER default to a vocal LoRA (`stage5_fi_vocal_xl`).
  - **T04:** Pre-render Finnish syllable-to-note alignment (`align_lyrics_to_notes`) runs before synthesis and attaches overflow warnings to `RenderResult.warnings`.
  - **T06:** `AceStepEngine.render()` serializes GPU access behind a lock so two 4B XL renders never collide on 28 GB Intel Arc XPU.
- **ENG-2 (Pre-GPU Idempotent Cache Hit):** `StudioRunner.render_realization()` resolves `project.bpm` and `project.key` tags into `Derivation.inputs`, computes the deterministic `recipe_hash` BEFORE calling `engine.render()`, and returns the existing `Realization` node immediately (0 engine calls) if already materialized in the graph and present in `AudioBlobStore`.
- **ENG-3 (Zero `core/` Coupling Violation):** `core/` remains 100% pure stdlib (`G06-core-boundary` green).

## Worked Examples (Graduate Directly into `tests/test_engine_bridge.py`)

- **POS-01 (Named DAG Tags + Derived Key Binding + Undo/JSON):**
  Create `Decimal(120)` -> `bind_tag("project.bpm", bpm.id)`. Run `runner.detect_and_derive_key(g, piano_phrase.id, bind_project_key=True)` -> creates immutable `text` node `"C# major"` and binds `project.key` to it! `g.resolve_tag("project.key").as_text() == "C# major"`. `save_json()` + `load_json()` preserves all tags; `undo()` reverts a rebinding cleanly.
- **POS-02 (DAG-Driven Offline Render + Pre-GPU Idempotent Cache Hit + Stale Propagation):**
  Register `GuideSynthEngine` in `StudioRunner`. Call `runner.render_realization(g, phrase.id, voice.id, seed=42)` -> automatically wires `project.bpm` & `project.key` into `Derivation.inputs`, writes WAV to `AudioBlobStore`, records immutable `Realization` with pitch/chroma metrics. Second identical call invokes the engine **0 times** (idempotent hit!). Changing the `Decimal` node bound to `project.bpm` from `120` -> `124` immediately marks the `Realization` `is_stale == True`.
- **POS-03 (ACE-Step Request Resolution Enforcing T01, T03, T04):**
  Build an ACE-Step job payload via `AceStepEngine.build_worker_job()`:
  - Vocal request (`stage5_fi_vocal_xl`, `"Hiljainen huone"` without tag) -> resolves `stage5_fi_vocal_xl`, prepends `[Chorus]\n`, sets `steps=32, guidance_scale=2.6, lora_scale=0.82, lyric_lora_scale=1.0`, `config_path="acestep-v15-xl-base"`.
  - Vocal request with 28 syllables on 16 notes -> emits explicit `T04` overflow warning.
  - Instrument request (`role="instrument"`, default model) -> resolves `stage2_turbo_super` (`steps=8, guidance_scale=1.0, lora_scale=1.0`), `lyrics="[Instrumental]"`, NEVER picks `stage5_fi_vocal_xl`.
- **NEG-01 (Dangling Tag Target Rejected):**
  `g.bind_tag("project.bpm", "nonexistent")` raises `MissingNodeError`; loading JSON with a dangling tag raises `MissingNodeError`.
- **NEG-02 (Vocal Render Without Lyrics Rejected Before Engine Call):**
  Calling `runner.render_realization()` with a vocal `Voice` and empty-lyrics `Phrase` (and no `lyrics` `Text` node) raises `EmptyLyricsError` and calls the engine **0 times**.

## Blind Spots

- Offline tests mock the ACE-Step subprocess worker (`build_worker_job` + fake executor) and test real DSP through `GuideSynthEngine`; live Intel Arc XPU ACE-Step synthesis speed, VRAM footprint, and musical quality still require an on-hardware smoke test + human ear-check.
- Pre-render `align_lyrics_to_notes` warns on overflow without hard-blocking, because experimental/spoken passages (`[Spoken Word]`) intentionally exceed 1 syllable per note.
