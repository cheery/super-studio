# SPEC-023: Non-Blocking Render & Recompute Queue, Queued/Rendering Visual States & Empty Take Placeholders

**Status:** Implemented (`WRK-025`)
**Modules:** `core/kinds.py`, `core/graph.py`, `engine/runner.py`, `ui/server.py`, `ui/commands.py`, `ui/gesso_app.py`

## 1. Problem & Goals

Long-running neural renders (`finnish_svs`, `stem_synth`, `acestep`, `wasm_synth`, `arrangement.render`) currently degrade interactivity in four ways:
1. `node.recompute`, `graph.recompute_stale`, and `track.render` execute synchronously on the UI thread, freezing the window for seconds to minutes.
2. Even async `render.run` holds `StudioApp._lock` across `StudioRunner.render_realization()`, blocking concurrent UI edits (`note.add`, `node.rename`, `update_node`) until GPU inference finishes.
3. Creating a new take yields no `realization` node until rendering completes, so the user cannot see, focus, or place the pending take on a Track while it renders.
4. `STALE` nodes in the queue have no per-node `QUEUED` vs `RENDERING` visual state (and `render_busy` clears prematurely after the first job in a multi-job queue).

**Goals:**
- **Zero UI Freeze (Lock-Free Compute):** Acquire `StudioApp._lock` only for `< 1 ms` prepare/snapshot and `< 1 ms` commit; execute all engine inference and DSP rendering completely outside the lock on a single serialized FIFO worker thread (enforcing Trap `T06`: max 1 concurrent XPU render).
- **Empty Placeholder Takes:** Enqueueing a new take immediately creates a canonical `realization` node with `pending=True`, `audio_sha256=""`, and estimated `duration_sec`, then fills it in-place on completion.
- **Exact Mid-Render Provenance:** Committing a completed render records the exact `input_hashes` snapshotted *before* inference — if the user edited an upstream phrase/voice while rendering, the node receives valid audio *and* remains accurately `STALE` relative to the newer edit.
- **Clear Queue Visuals:** Every node in the queue shows distinct `QUEUED` (sky-blue `↻`) and `RENDERING` (violet `◌`) styling across Outliner, Local Lineage / Canvas, Track clips, Breadcrumbs, Take Inspector, and Phrase Render Bar, turning `FRESH` automatically when complete.

## 2. Core & Engine Contracts

### 2.1 `realization` Placeholder Payload (`core/kinds.py`, `core/graph.py`)
- `_normalize_realization` accepts optional `pending: bool` (defaults to `False`; omitted from normalized payload when `False` to preserve bit-identical hashes on all existing graphs!).
- When `pending=True`:
  - `audio_sha256` may be `""` (empty placeholder).
  - `ProvenanceGraph.is_stale(node_id)` returns `True` so an unfilled placeholder (e.g., after a crash/restart or error) is always recognized as needing recomputation.
- When `pending=False` (default): `audio_sha256` remains strictly non-empty (`allow_empty=False`).
- `ProvenanceGraph.commit_derived_payload(node_id, new_payload, *, input_hashes=None, record_undo=False)`:
  - Updates an existing derived node's payload in-place without invalidating undo/redo history for background completions.
  - Sets `origin.input_hashes` to `input_hashes` when provided (preserving exact snapshot provenance when upstream inputs mutated during async compute) or recomputes current hashes when `None`.

### 2.2 Lock-Free 3-Phase Runner Helpers (`engine/runner.py`)
1. `prepare_realization_placeholder(graph, phrase_id, voice_id, ...) -> tuple[Node, bool]`:
   - Runs fast validation (`EmptyLyricsError`, unknown engine) and Ship-Anchor lookup (`cache_hit=True` returns existing fresh node immediately).
   - If an identical `pending=True` placeholder already exists for the exact recipe, returns `(existing, False)` without creating duplicates.
   - Otherwise derives a new `realization` node with `pending=True`, `audio_sha256=""`, estimated `duration_sec = length_bars * 4 * 60 / bpm`, and returns `(node, False)`.
2. `snapshot_recompute_job(graph, node_id) -> PreparedRecomputeJob | None`:
   - Runs fast under lock (`< 1 ms`). For slow audio commands (`audio.render.*`, `arrangement.render`, `track.bounce`, `mix_board.bounce`, `fx_chain.apply`, `voice.synthesize_ref`), extracts all immutable inputs (`RenderRequest` / audio paths / DSP configs) plus `expected_input_hashes` so execution can run 100% lock-free.
   - For instant pure-CPU commands (`decimal.transform`, `phrase.*`, `key.detect`), executes synchronously in `< 1 ms` and returns `None`.
3. `execute_recompute_job(job: PreparedRecomputeJob) -> dict[str, Any]`:
   - Pure lock-free execution: calls `engine.render(req)` / DSP synthesis and stores the resulting WAV in `blob_store`, returning the normalized `realization` payload (`pending=False`, real `audio_sha256`, `duration_sec`, `metrics`).
4. `commit_recompute_job(graph, job, payload) -> bool`:
   - Under lock (`< 1 ms`): if `job.node_id` still exists in `graph`, commits `payload` with `input_hashes=job.expected_input_hashes`. If deleted mid-render, discards cleanly and returns `False`.

### 2.3 Silent Placeholder Safety (`engine/runner.py`, `ui/gesso_app.py`)
- Any clip referencing a `pending=True` / `audio_sha256=""` realization is skipped safely during Track playback (`_sync_audio_for_track`), waveform loading (`_get_clip_peaks`), and offline arrangement mixing (with a non-fatal warning) instead of raising `FileNotFoundError`.

### 2.4 Queue Manager & Command Integration (`ui/commands.py`, `ui/gesso_app.py`)
- `GessoStudioApp` maintains thread-safe queue state:
  - `_queued_node_ids: list[str]` (FIFO ordered pending IDs)
  - `_rendering_node_id: str | None` (currently executing ID)
  - `render_node_status(node_id) -> Literal["rendering", "queued", None]`
  - `render_busy` property: `True` iff `_rendering_node_id is not None or bool(_queued_node_ids)`.
- Interactive UI hooks pass `async=true` on `render.run`, `node.recompute`, `graph.recompute_stale`, and `track.render`. Synchronous CLI/test calls without `async=true` retain exact existing synchronous behavior.
- Enqueueing an already-queued/rendering `node_id` deduplicates cleanly.

## 3. Worked Examples (POS & NEG)

### POS-01: Empty Placeholder Take + Non-Blocking Concurrent Edit
1. User clicks `✦ Render` on `phrase_piano` + `voice_piano` (`seed=99`) backed by a slow engine (`1.5 s` blocked on `threading.Event`).
2. `render.run ... async=true` returns in `< 20 ms`, creating `real_xxxx` with `payload["pending"] == True`, `audio_sha256 == ""`, `duration_sec > 0`, and `render_node_status("real_xxxx") in ("queued", "rendering")`.
3. While the engine is STILL blocked, user executes `note.add phrase_vocal ...` and `node.rename phrase_vocal "Renamed"` -> both succeed in `< 20 ms` (zero lock stall!).
4. Releasing the engine fills `real_xxxx` in-place (`pending` absent/False, valid `audio_sha256` in `blob_store`), clears queue status, and `graph.is_stale("real_xxxx")` becomes `False` (`FRESH`).

### POS-02: Queued Stale Recompute Transitions `STALE -> QUEUED -> RENDERING -> FRESH`
1. Two takes (`take_a`, `take_b`) become `STALE` after changing `#project.bpm`.
2. User clicks `↻ Stale` (`graph.recompute_stale active_only=false async=true`).
3. Immediately: `take_a` enters `rendering` (violet `◌`), `take_b` enters `queued` (sky-blue `↻`), `render_busy == True`, Topbar overlay shows `(+1 queued)`.
4. After `take_a` finishes: `take_a` is `FRESH`, `take_b` transitions to `rendering`, `render_busy` stays `True`.
5. After `take_b` finishes: both are `FRESH`, `render_busy == False`, overlay clears.

### NEG-01: Mid-Render Upstream Edit Preserves Staleness
1. `take_1` starts rendering from `phrase_piano` (`hash_v1`).
2. While `take_1` is blocked inside `engine.render()`, user adds a note to `phrase_piano` (`hash_v2`).
3. `take_1` finishes and commits `audio_sha256` with `expected_input_hashes` (`hash_v1`).
4. `take_1` now has playable `v1` audio (`pending=False`), AND `graph.is_stale("take_1")` is STILL `True` (not silently marked fresh!).

### NEG-02: Deleting a Queued or Rendering Node Never Crashes
1. `take_del` is queued/rendering while blocked.
2. User deletes `take_del` (`node.delete take_del cascade=true`).
3. Worker skips/discards commit cleanly, `take_del` stays deleted, no exception escapes, and subsequent queued jobs continue normally.

## 4. Declared Blind Spots
- Background rendering uses in-process Python threads against a single worker queue; multi-process cancellation of a mid-flight PyTorch GPU forward pass is not implemented (deleting an actively rendering node discards its output on completion rather than killing the GPU subprocess).
- Visual polish (exact color contrast of `QUEUED` sky-blue vs `RENDERING` violet vs `STALE` amber) is verified via golden PNG inspection, not only unit assertions.
