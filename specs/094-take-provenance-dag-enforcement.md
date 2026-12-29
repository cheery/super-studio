# SPEC-094: Take Editing Provenance-DAG Enforcement & Live Derived Take Operations (`WRK-104`)

- **Status:** Verified (shipped 2026-12-29)
- **Work Card:** `WRK-104`
- **Owner:** Core (`core/graph.py`) + Engine (`engine/runner.py`) + CommandBus (`ui/cmd/sampler.py`) + Gesso UI (`ui/gesso/{editors_extra,take_editor}.py`)

---

## 1. Problem & Goal

Super Studio's core invariant is **Provenance First**: derived nodes (`node.is_derived` / `not node.is_editable`) are immutable recipes in the Provenance DAG (`origin = Derivation(...)`), and can only be edited in-place after an explicit **`Thaw`** (`node.thaw` → `ThawOrigin`).

An audit of Take Editor audio operations (`take.trim`, `take.trim_silence`, `take.split`, `take.normalize`, `take.denoise`, `take.reverse`) revealed three provenance gaps:
1. **Detached orphan copies instead of live DAG derivations:** Operating on an immutable derived take (or saving a slice / splitting any take) created an unlinked `origin=None` node with only a passive `metadata["cropped_from"]` / `metadata["reversed_from"]` string. No DAG edge appeared in Graph View, and editing/recomputing the upstream `Phrase`, `Voice`, or parent `Take` never marked the cropped/split/reversed/denoised take `STALE` or allowed `↻ Recompute`.
2. **Missing Take-transform recomputation in `StudioRunner`:** `StudioRunner._recompute_single_stale()` handled `decimal.transform`, `phrase.*`, `audio.render.*`, `track.bounce`, and `arrangement.render`, but had no handler for `take.*` derivations.
3. **Opaque Take Inspector provenance UX:** Unlike Value/Phrase/Track editors, the Take Inspector did not surface a 1-click **`☀ Thaw`** button (`btn_insp_thaw`) for derived takes, did not distinguish `ƒ DERIVED` vs `✎ THAWED` vs `✎ SOURCE` in the header, and did not visually distinguish live DAG derivation actions (`ƒ`) from in-place edits on editable/thawed takes.

---

## 2. Canonical Provenance Rules for `take.*` Operations

### Rule A — Fail-Closed Immutability (Thaw-Before-In-Place-Edit)
- Any `take.*` command (`take.trim`, `take.trim_silence`, `take.normalize`, `take.denoise`, `take.reverse`) called with `as_new=false` on a **derived/immutable** take (`not take.is_editable`) MUST fail closed (`ValueError` / `ImmutableNodeError`) without mutating the node, instructing the user to **`Thaw`** first (or omit `as_new=false` to derive a live DAG child).
- Only **editable** takes (`origin is None` source/mic/imported takes, or `ThawOrigin` explicitly thawed copies) may be mutated in place (with full 1-step Undo and immutable `AudioBlobStore` WAV blobs preserved on disk).

### Rule B — Live DAG Derivations for All Derived Outputs
Whenever a `take.*` command produces a new take node (`as_new=true`, `as_new=auto` on a derived take, or `take.split` which always produces two outputs):
- It MUST create a real immutable `Derivation` via `ProvenanceGraph.derive()` / `ProvenanceGraph.derive_many()` with `inputs={"take": (parent_take_id,)}` and canonical `params`:
  - `take.trim`: `params={"start": str(s0), "end": str(s1), "fade_ms": str(fade_ms)}`
  - `take.trim_silence`: `params={"threshold_db": str(thresh_db), "pad_ms": str(pad_ms), "fade_ms": str(fade_ms)}`
  - `take.split`: `derive_many("take.split", inputs={"take": tid}, outputs={"left": ..., "right": ...}, params={"at": str(at_sec), "fade_ms": str(fade_ms)})` (1 atomic Undo step; both siblings share `invocation_hash`)
  - `take.normalize`: `params={"peak_db": str(peak_db)}`
  - `take.denoise`: `params={"hpf_hz": str(hpf_hz), "strength": str(strength)}`
  - `take.reverse`: `params={"fade_ms": str(fade_ms)}`
- Legacy `metadata["cropped_from"]` / `metadata["reversed_from"]` keys remain populated for backward compatibility, while real DAG edges live in `origin.inputs["take"]`.
- `ProvenanceGraph.derive_many()` gains optional backward-compatible `names: Mapping[str, str] | None = None` and `metadata_by_key: Mapping[str, Mapping[str, Any]] | None = None` kwargs so `take.split` sets both `name` (`Pt 1`, `Pt 2`), `label`, and `metadata` atomically in 1 Undo step.

### Rule C — Automatic Staleness Propagation & Topological Recomputation (`engine/runner.py`)
- In `StudioRunner._recompute_single_stale()` (shared by `recompute_node()`, `recompute_all_stale()`, and inline fast-CPU `snapshot_async_recompute()`):
  - Handle `orig.command in ("take.trim", "take.trim_silence", "take.split", "take.normalize", "take.denoise", "take.reverse")`.
  - Load the upstream `take` node's updated `audio_sha256` from `self.blob_store`, re-run the exact pure-NumPy DSP transform (`trim_audio_buffer`, `detect_silence_bounds`, `normalize_audio_buffer`, `denoise_audio_buffer`, `reverse_audio_buffer`), clamp `start`/`end`/`at` cleanly to the updated upstream duration when upstream shortened, write the new blob to `self.blob_store`, and commit via `graph.recompute_stale(node_id, new_payload)`.
  - Chained derivations (e.g., `Phrase + Voice -> Render -> take.trim -> take.reverse`) propagate staleness end-to-end and recompute in topological order with one click (`node.recompute`).

---

## 3. Take Inspector & Sample Chopper UI (`ui/gesso/{editors_extra,take_editor}.py`)

1. **Take Inspector Header (`editors_extra.py`):**
   - Explicitly display provenance mode in the subtitle: `ƒ DERIVED` (amber/sky), `✎ THAWED` (teal), or `✎ SOURCE` (green).
   - When `not real.is_editable`, render an amber **`☀ Thaw`** (`btn_insp_thaw`) button right beside `↻ Recompute` so users can thaw any derived take into an editable copy with 1 click.
   - Display `Derivation Recipe Inputs` cleanly for derived `take.*` nodes (showing `take -> <Parent Take>` clickable link + op name `take.reverse`, `take.trim`, etc.).
2. **Sample Chopper Toolbar (`take_editor.py`):**
   - When `not real.is_editable`, prefix non-destructive transform actions with the live-DAG `ƒ` mark (`ƒ Crop`, `ƒ Slice`, `ƒ Split`, `ƒ Denoise`, `ƒ Norm`, `ƒ Rev`) and show a clear subtle status note (`ƒ Derived · creates live DAG child (Thaw to edit in-place)`), while keeping all buttons comfortably aligned at both `1280×720` and `1024×720`.

---

## 4. Worked Examples (`POS` / `NEG`)

- **POS-01 (Live Derived Chain + Topological Recompute):** Render `Phrase + Voice -> take_raw`, run `take.trim take_raw start=0 end=0.5`, then `take.reverse <trimmed>`. Verify `origin.command == "take.trim"` / `"take.reverse"`, `origin.inputs == {"take": (parent,)}`, and `g.upstream(rev_id, recursive=True)` reaches `phrase` and `voice`. Edit `Phrase` (change note pitch) → `take_raw`, `trimmed`, and `rev` all become `STALE`. Run `recompute_node(rev_id)` → all three refresh in topological order and `rev`'s audio matches the newly rendered, trimmed, reversed phrase!
- **POS-02 (`take.split` Atomic Live Siblings + Undo):** Run `take.split take_raw at=0.5` → produces `left` and `right` derived nodes sharing `invocation_hash` (`g.sibling_outputs(left.id)` contains both), both with `origin.command == "take.split"`, `origin.inputs == {"take": (take_raw.id,)}`, and 1 `history.undo` removes both atomically.
- **POS-03 (Thaw-Before-In-Place-Edit):** Call `node.thaw take_raw` → creates `take_thawed` (`ThawOrigin`, `is_editable == True`). Calling `take.reverse take_thawed` mutates `take_thawed` in place (with 1-step Undo restoring the pre-reverse blob) without modifying `take_raw`.
- **POS-04 (UI Provenance Visibility):** In headless Gesso (`1280×720`), opening a derived take shows `btn_insp_thaw` (`☀ Thaw`), `ƒ DERIVED` header, `ƒ Rev` / `ƒ Crop` chopper labels, and clickable `take -> <parent>` recipe input; clicking `btn_insp_thaw` switches focus to the editable thawed copy showing `✎ THAWED` and direct `✂ Crop` / `⇄ Rev` labels.
- **NEG-01 (Fail-Closed In-Place Edit on Derived Take):** Calling `take.trim`, `take.trim_silence`, `take.normalize`, `take.denoise`, or `take.reverse` with `as_new=false` on ANY derived take (`audio.render.*` OR derived `take.*`) fails closed with a clear Thaw error and leaves `audio_sha256` and graph version unchanged.
- **NEG-02 (Idempotent Re-Derivation Without Clutter):** Running `take.reverse take_raw fade_ms=5` twice with identical parameters reuses the existing derived node instead of creating duplicate sibling copies.
