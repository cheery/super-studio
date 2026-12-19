# Spec 001: Provenance-First DAG (`core/`)
- **Status:** draft (awaiting founder review before `WRK-001` implementation)

## Problem & Scope

In `~/daw` v1, every musical sketch had to live inside a rigid `Track -> Clip -> Take` hierarchy while provenance was bolted on late as a read-only JSON log. That caused:
- Unsaved piano-roll notes vanishing when clicking another track;
- Lyrics buried only inside `take.provenance.params` while `track.symbolic.lyrics` stayed empty;
- Manual Python scripts needed just to upgrade existing songs to Stage 5 or reuse an 8-bar motif across Intro/Verse/Outro.

**Scope of `core/`:** A pure-Python, zero-ML, deterministic **Provenance-First Directed Acyclic Graph (DAG)** with content-addressed hashing, automatic `stale` invalidation, immutable history snapshots (Undo/Redo), and clean JSON persistence.

**Explicit Non-Goals:** Audio DSP/playback, GPU inference, HTTP serving, or backward compatibility with `~/daw` v1 `project.json`.

## Invariants & Worked Examples

### Node Types (Single Source of Truth)
1. **`SongMap`**: `id`, `bpm`, `key`, `time_sig`, ordered `sections` (`name`, `start_bar`, `end_bar`, `chords`).
2. **`Phrase`**: Reusable musical idea (`id`, `name`, `length_bars`, `notes`: `[{start_beat, dur_beats, pitch, velocity, syllable?}]`, `lyrics_text`, `language`). Not bound to a single track!
3. **`Voice`**: Reusable instrument/vocal profile (`id`, `name`, `kind`: `"vocal" | "instrument"`, `caption`, `engine_id`, `model_ref`, `default_params`, optional `timbre_ref_sha`).
4. **`Realization`**: Derived audio artifact node referencing upstream IDs (`phrase_id`, `song_map_id`, `section_name`, `voice_id`, `context_realization_ids`, `seed`, `params`) + recorded `recipe_hash` and `audio_sha256`.
5. **`MixChannel` & `MixChain`**: Non-destructive mixer recipe (`gain_db`, `pan`, `mute`, `solo`, ordered `fx`: `[HPF, EQ, Comp, Space]`, `sends`) referencing one or more placed `Realization` instances on the arrangement timeline.

### Core Invariants
- **INV-1 (Acyclicity):** Adding an edge that creates a cycle in the provenance graph MUST raise `CycleError` and leave graph state unchanged.
- **INV-2 (Deterministic Recipe Hash):** `compute_recipe_hash(realization)` depends strictly on the canonical JSON of its upstream `Phrase`, `Section`/`SongMap`, `Voice`, `context` hashes, `seed`, and `params`. Identical inputs always yield the identical SHA-256 hex digest.
- **INV-3 (Automatic Stale Propagation):** Mutating any upstream `Phrase`, `Voice`, or `SongMap` section immediately flips `is_stale(realization) == True` for every dependent `Realization` without mutating historical `audio_sha256` blobs.
- **INV-4 (Atomic Persistence & Undo/Redo):** Every graph mutation creates a reversible history step; `undo()` restores the exact prior node hashes and clears/restores `stale` status identically.
- **INV-5 (Canonical Lyrics):** Vocal `Realization` nodes MUST read lyrics from their referenced `Phrase` (or an explicit forked child `Phrase`) — never as unlinked orphan strings hidden only inside render params.
- **INV-6 (Headless Purity):** `core/` imports ONLY Python stdlib (enforced mechanically by `G06-core-boundary`).

### Worked Examples (Graduate Directly into `tests/test_provenance_dag.py`)

- **POS-01 (Motif Reuse + Stale Propagation):**
  Create `Phrase("piano_motif", 8 bars, 30 notes)` -> place in `Intro` and `Outro` -> attach `Realization("r_intro")` and `Realization("r_outro")` both referencing `piano_motif` + `Voice("felt_piano")`. Initially both `is_stale == False`. Edit 1 note in `piano_motif` -> **both** `r_intro` and `r_outro` become `is_stale == True` immediately, while unrelated `Realization("r_bass")` remains `is_stale == False`.
- **POS-02 (1-Click Model Upgrade / Fork):**
  Clone `Voice("fi_singer_stage5")` -> `Voice("fi_singer_svs2")` and call `fork_realization("r_chorus", voice_id="fi_singer_svs2")` -> creates a new sibling `Realization` pointing to the exact same `Phrase` (notes + lyrics) and `Section`, preserving the original take for instant A/B comparison.
- **POS-03 (Undo Restores Exact Clean State):**
  After POS-01's note edit makes `r_intro` stale, calling `graph.undo()` restores `piano_motif`'s original content hash and `is_stale("r_intro") == False`.
- **NEG-01 (Cycle Rejection):**
  Attempting to make `Realization("A")` depend on `Realization("B")` when `B` already depends on `A` raises `CycleError` and leaves both nodes unmodified.
- **NEG-02 (Missing Upstream Reference):**
  Creating a `Realization` referencing a nonexistent `phrase_id` or `voice_id` raises `MissingNodeError`.
- **NEG-03 (Orphan Vocal Lyrics Rejected):**
  Creating a `Realization` for a `Voice(kind="vocal")` whose referenced `Phrase` has empty `lyrics_text` AND no note syllables raises `EmptyLyricsError` (preventing `piano.daw`-style hidden-lyric bugs).

## Blind Spots

- Pure DAG hashing and `stale` flags cannot verify whether a re-rendered audio file actually *sounds* better, stays in tune, or mixes cleanly with sibling channels — audio ear-checks and offline `engine/eval.py` metrics remain mandatory.
- Content hashing treats a 1-velocity note tweak identically to a full melody rewrite; future smart UI diffing may distinguish cosmetic vs. structural staleness.
