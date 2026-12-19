# Spec 001: Provenance-First Extensible DAG (`core/`)
- **Status:** approved (refined with founder feedback on 2026-12-19)

## Problem & Scope

In `~/daw` v1, every musical sketch had to live inside a rigid `Track -> Clip -> Take` hierarchy while provenance was bolted on late as a read-only JSON log. That caused:
- Unsaved piano-roll notes vanishing when clicking another track;
- Lyrics buried only inside `take.provenance.params` while `track.symbolic.lyrics` stayed empty;
- Manual Python scripts needed just to upgrade existing songs to Stage 5 or reuse an 8-bar motif across Intro/Verse/Outro.

**Scope of `core/`:** A pure-Python, zero-ML, deterministic, **extensible Provenance-First Directed Acyclic Graph (DAG)** with:
- an extensible `NodeKindRegistry` (from primitive `text` and `decimal` nodes up to `song_map`, `phrase`, `voice`, `realization`, `mix_channel`, `mix_chain`, and future custom kinds);
- generalized multi-output provenance (`Derivation(command, inputs, output_key, params)`);
- strictly **immutable** derived nodes + **idempotent** derivation;
- explicit **`thaw()`** editable copies carrying a removable `ThawOrigin` lineage link;
- content-addressed SHA-256 hashing, transitive `stale` propagation, Undo/Redo, and atomic JSON persistence.

**Explicit Non-Goals:** Audio DSP/playback, GPU inference, HTTP serving, or backward compatibility with `~/daw` v1 `project.json`.

## Core Model & Invariants

### 1. Extensible Node Kinds (`NodeKindRegistry`)
Every node has `(id, kind, payload, content_hash, origin, label, metadata)`. New kinds can be registered at runtime without changing the DAG engine. Built-in kinds:
1. **`text`**: `{"value": str, "language"?: str, "role"?: str}` — reusable lyrics, captions, prompts, or names.
2. **`decimal`**: `{"value": canonical Decimal string, "unit"?: str}` — exact arbitrary-precision numeric parameter (BPM, gain_db, guidance_scale, swing) with zero float hash drift.
3. **`song_map`**: `bpm` (Decimal), `key`, `time_sig`, ordered `sections` (`name`, `start_bar`, `end_bar`, `chords`).
4. **`phrase`**: Reusable musical idea (`name`, `length_bars`, `notes`: `[{start_beat, dur_beats, pitch, velocity, syllable?}]`, `lyrics_text`, `language`). Not bound to a single track.
5. **`voice`**: Reusable instrument/vocal profile (`name`, `role`: `"vocal" | "instrument"`, `caption`, `engine_id`, `model_ref`, `default_params`, optional `timbre_ref_sha`).
6. **`realization`**: Derived audio artifact payload (`audio_sha256`, `sample_rate`, `duration_sec`, optional `section_name`, `metrics`).
7. **`mix_channel`**: Non-destructive channel recipe (`name`, `gain_db`, `pan`, `mute`, `solo`, ordered `fx`, `sends`, `placements`).
8. **`mix_chain`**: Master bus recipe (`name`, `master_gain_db`, `target_lufs`, `channel_ids`, `master_fx`).

### 2. Three Node Origin / Mutability States
- **Source node (`origin=None`, editable):** Human-authored node. Directly editable via `update_node()`.
- **Derived node (`origin=Derivation(command, inputs, output_key, params, recipe_hash, invocation_hash)`, immutable):** Produced by a command over upstream nodes.
  - `inputs`: named slots mapping `slot_name -> tuple[node_id, ...]`.
  - `output_key`: discriminator (default `"out"`) distinguishing multiple sibling nodes produced by a single command invocation (e.g. `"melody"` vs. `"chords"`, or `"vocals"` vs. `"bass"`). Siblings share `invocation_hash` and differ by `output_key` / `recipe_hash`.
  - **Strictly immutable:** direct `update_node()` raises `ImmutableNodeError`.
- **Thawed copy (`origin=ThawOrigin(source_node_id, source_content_hash, source_recipe_hash)`, editable):** Created via `thaw(node_id)` to obtain an editable copy of an immutable derived node (e.g. generated notes or lyrics) while preserving soft provenance back to its source. Its `ThawOrigin` can be removed at any time via `detach_thaw_origin(node_id)` (converting it into an independent Source node).

### 3. Core Invariants
- **INV-1 (Acyclicity):** Any dependency edge creation that introduces a cycle MUST raise `CycleError` and leave graph state unchanged.
- **INV-2 (Deterministic Hashing & Idempotency):** `content_hash` depends strictly on `(kind, canonical_payload)` (with canonical `Decimal` normalization, excluding UI `metadata`). `recipe_hash` depends strictly on `(command, resolved_upstream_content_hashes, output_key, params)`. Calling `derive()` or `derive_many()` again with the identical recipe is **idempotent** (returns the existing derived node(s) without duplicating nodes or history).
- **INV-3 (Transitive Stale Propagation):** Mutating an upstream editable node (`phrase`, `text`, `decimal`, `voice`, `song_map`, etc.) immediately flips `is_stale(derived) == True` for every direct **and transitive** dependent derived node without mutating historical payloads or `audio_sha256` blobs.
- **INV-4 (Immutability + Thaw Workflow):** Direct `update_node()` on a derived node raises `ImmutableNodeError`. Calling `thaw(derived_id)` creates an editable copy with a removable `ThawOrigin`; calling `detach_thaw_origin(thawed_id)` clears `origin` cleanly (and is rejected on non-thawed nodes with `InvalidThawError`).
- **INV-5 (Atomic Persistence & Undo/Redo):** Every mutating operation creates a reversible history step; `undo()` / `redo()` restore exact prior node hashes, origins, and `stale` states. JSON persistence uses atomic file replacement (`os.replace`).
- **INV-6 (Canonical Vocal Lyrics):** Deriving a `realization` whose upstream `voice` has `role == "vocal"` requires non-empty lyrics either on the referenced `phrase` (`lyrics_text` or note `syllable`s) OR on an upstream `text` node in `inputs["lyrics"]` — otherwise raises `EmptyLyricsError`.
- **INV-7 (Headless Purity):** `core/` imports ONLY Python stdlib (enforced mechanically by `G06-core-boundary`).

### 4. Worked Examples (Graduate Directly into `tests/test_provenance_dag.py`)

- **POS-01 (Motif Reuse + Transitive Stale Propagation + Primitive Nodes):**
  Create `Decimal("120.00")` BPM node + `Text("auto on punainen")` lyrics node + `Phrase("piano_motif", 8 bars)` -> derive `Realization("r_intro")` and `Realization("r_outro")` referencing `piano_motif` + `Voice("felt_piano")`, plus a downstream derived node `Realization("r_master")` depending on `r_intro`. Edit 1 note in `piano_motif` -> `r_intro`, `r_outro`, AND transitive `r_master` all become `is_stale == True`, while unrelated `r_bass` stays `False`. Editing `Decimal("120.00")` to `Decimal("120")` produces the identical canonical `content_hash` (no false staleness!).
- **POS-02 (Multi-Output Idempotent Derivation):**
  Call `derive_many("compose.idea", inputs={"prompt": prompt_id}, outputs={"melody": ("phrase", ...), "bpm": ("decimal", "128"), "title": ("text", "Yö")})` -> creates 3 immutable derived nodes sharing `invocation_hash` and distinguished by `output_key`. Calling `derive_many` again with identical inputs/params is idempotent and returns the exact same 3 node IDs without adding duplicate nodes or history steps.
- **POS-03 (Immutability + Thaw + Edit + Detach Origin):**
  Take the derived `"melody"` node from POS-02 -> direct `update_node` raises `ImmutableNodeError`. Call `thaw(melody.id)` -> creates editable copy with `ThawOrigin(source_node_id=melody.id)` -> `update_node(copy.id, ...)` succeeds while `melody` stays unchanged. Call `detach_thaw_origin(copy.id)` -> `origin` becomes `None` (standalone editable source node).
- **POS-04 (1-Click Model Upgrade / Fork):**
  Clone `Voice("fi_singer_stage5")` -> `Voice("fi_singer_svs2")` and call `fork_derivation("r_chorus", input_overrides={"voice": svs2_id}, payload=...)` -> creates a new immutable sibling `Realization` pointing to the exact same `Phrase` (notes + lyrics) and `SongMap`, preserving the original take for instant A/B comparison.
- **POS-05 (Undo/Redo + Atomic JSON Round-Trip):**
  After editing `piano_motif` makes `r_intro` stale, `graph.undo()` restores `piano_motif`'s original hash and `is_stale("r_intro") == False`; `graph.redo()` reapplies it. `save_json()` + `load_json()` preserves all `Decimal` values, `Derivation`s, `ThawOrigin`s, and `stale` states identically.
- **POS-06 (Runtime Extensibility):**
  Register a brand-new custom kind `"chord_chart"` on `NodeKindRegistry` and derive/thaw/persist nodes of that kind without modifying `core/`.
- **NEG-01 (Cycle Rejection):**
  Attempting to wire a dependency cycle (`A -> B -> A` or self-loop `A -> A`) raises `CycleError` and leaves the graph unmodified.
- **NEG-02 (Missing Upstream Reference):**
  Deriving a node referencing a nonexistent upstream node ID raises `MissingNodeError`.
- **NEG-03 (Orphan Vocal Lyrics Rejected):**
  Deriving a `realization` for a `Voice(role="vocal")` whose referenced `phrase` has empty `lyrics_text` AND no note syllables (and no non-empty upstream `text` node in `inputs["lyrics"]`) raises `EmptyLyricsError`.
- **NEG-04 (Direct Mutation of Derived Node & Invalid Detach Rejected):**
  Calling `update_node()` on a derived node raises `ImmutableNodeError`. Calling `detach_thaw_origin()` on a derived or plain source node raises `InvalidThawError`.

## Blind Spots

- Pure DAG hashing and `stale` flags cannot verify whether a re-rendered audio file actually *sounds* better, stays in tune, or mixes cleanly with sibling channels — audio ear-checks and offline `engine/eval.py` metrics remain mandatory.
- Content hashing treats a 1-velocity note tweak identically to a full melody rewrite; future smart UI diffing may distinguish cosmetic vs. structural staleness.
