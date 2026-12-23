# SPEC-034 — `ƒ Lab`: Graphical Procedural Phrase Algebra Workbench (`WRK-039`)

**Status:** Verified (shipped)

## Problem

Super Studio's Provenance-First DAG already supports rich procedural composition (`phrase.chords`, `phrase.euclidean`, `phrase.arpeggiate`, `phrase.apply_rhythm`, `phrase.harmonize`, `phrase.concat`, `phrase.merge`, `phrase.repeat`, `phrase.humanize`, `phrase.transpose`), yet:
1. All procedural tools are hidden inside a modal dialog (`ƒ Gen`), making multi-step motif composition (such as building `A + Tail 1 + A + Tail 2` in `kelkun`) slow and opaque.
2. Core classical motif transformations — **Slice** (`phrase.slice`), **Invert** (`phrase.invert`), **Retrograde** (`phrase.retrograde`), and **Time-Scale** (`phrase.scale_time` `×0.5` / `×2`) — are missing.
3. Derived procedural phrases cannot have their parameters or `concat` input order tweaked live in place without creating duplicate nodes and re-wiring downstream consumers.
4. Putting a non-node-kind workbench inside the Revolver Bar would break the Revolver's clean 1:1 canonical node-kind metaphor (`Phrase | Voice | Take | Track | Mixer | Score`).

## Design Contract

### 1. Pure Core Motif Algebra (`core/procedural.py`, `G06-core-boundary` clean)
- `slice_phrase(src_payload, *, start_bar=0.0, end_bar=None, name="")`:
  - Extracts notes overlapping `[start_beat, end_beat)` (using the phrase's `time_sig` / `beats_per_bar`), shifts starts by `-start_beat`, clamps overhanging note ends at `end_beat - start_beat`, preserves velocities/syllables/shells, sets `length_bars = end_bar - start_bar`.
  - Rejects invalid bounds (`start_bar < 0`, `end_bar <= start_bar`, `start_bar >= src_bars`).
- `invert_phrase(src_payload, *, axis_pitch=None, key="C major", diatonic=True, name="")`:
  - Reflects note pitches around `axis_pitch` (defaults to the first note's pitch, or `60` if empty).
  - When `diatonic=True`, reflects scale-degree steps inside `key` (snapping axis & notes to scale steps so the inverted melody stays strictly in key).
  - When `diatonic=False`, reflects chromatically (`2 * axis - pitch`, clamped to MIDI `0..127`).
- `retrograde_phrase(src_payload, *, name="")`:
  - Reverses note order in time within `total_beats = length_bars * bpb`: `new_start = max(0.0, total_beats - (start + dur))`, preserving durations, pitches, velocities, syllables, shells.
- `scale_time_phrase(src_payload, *, factor=0.5, name="")`:
  - Scales note starts, durations, and `length_bars` by `factor ∈ [0.125, 8.0]` (e.g. `0.5` = double-time diminution, `2.0` = half-time augmentation).

### 2. Live In-Place Derivation Editing (`core/graph.py`)
- `ProvenanceGraph.update_derivation_in_place(node_id, new_payload, *, new_params=None, new_inputs=None, new_label=None)`:
  - Updates an existing derived node's `origin.params` and/or `origin.inputs`, validates acyclicity when `new_inputs` changes, recomputes `recipe_hash` / `invocation_hash` / `content_hash`, updates auto-label if the node was auto-named, and pushes 1 atomic Undo snapshot.
  - Rejects non-derived nodes (`ValueError`) and cyclic input references (`CycleError`).
- `StudioRunner.update_procedural_phrase(graph, node_id, *, params=None, inputs=None)`:
  - Re-evaluates the procedural `phrase.*` derivation with updated params/inputs, applies `update_derivation_in_place`, and immediately recomputes any fast CPU downstream `phrase.*` nodes in topological order (`< 2 ms`) so the entire phrase graph updates live.

### 3. Topbar Workspace Placement & `ƒ Lab` UI (`ui/gesso_app.py`)
- **Topbar 3 Workspace Lenses** (Revolver stays 100% pure for the 6 canonical node kinds):
  - `[♪ Editor]` (`view_mode == "editor"`)
  - `[∞ Lineage]` (`view_mode == "canvas"`)
  - `[ƒ Lab]` (`view_mode == "lab"`, command `view.lab`)
- **Action Palette Toolbar:**
  - Create sources: `+ Phrase`, `+ Chords`, `+ Euclid`
  - Single-phrase transforms: `⇅ -12`, `⇅ +12`, `✂ Slice`, `↕ Invert`, `⇄ Retro`, `◷ ×0.5`, `◷ ×2`, `♫ Arp`, `♯ Harm`, `×2 Rep`, `≈ Hum`
  - Multi-phrase combinators (operating on ordered selection `① ② ③ ...`): `⛓ Concat`, `⧉ Merge`, `⚡ Rhy×Harm`
- **Visual Phrase Graph Canvas:**
  - Shows all `phrase` nodes laid out topologically left-to-right with smooth Bézier derivation edges + op badges.
  - Each card shows title, bar/note count, `ƒ` badge for derived nodes, **live GPU mini piano-roll silhouette**, inline **`▶`** audition button, and ordered selection badge (`①`, `②`, `③`, ...).
  - Left-click selects; `Shift+Click` toggles/appends ordered chain selection; double-click jumps straight into `♪ Phrase` Editor; right-click opens `NodeContextMenu`.
- **Right Live Derivation Inspector:**
  - Displays selected phrase info + `✎ Edit Notes`, `▶ Play`, `Thaw Copy` (if derived), `× Del`.
  - For any derived procedural phrase (`phrase.transpose`, `phrase.slice`, `phrase.invert`, `phrase.retrograde`, `phrase.scale_time`, `phrase.chords`, `phrase.euclidean`, `phrase.arpeggiate`, `phrase.harmonize`, `phrase.humanize`, `phrase.repeat`, `phrase.concat`, `phrase.merge`, `phrase.apply_rhythm`), renders live parameter controls — including an interactive **`Concat` / `Merge` Sequence Builder** (`+ Add Phrase`, `↑`, `↓`, `×`) that updates the node and all downstream phrases live in place.

## Worked Examples (POS / NEG)

- **POS-01 (Motif Algebra):** Given a 4-bar `C major` phrase `C4(b0,1), E4(b1,1), G4(b2,2), C5(b8,4)`:
  - `slice_phrase(..., start_bar=0, end_bar=1)` -> 1-bar phrase containing `C4(b0,1), E4(b1,1), G4(b2,2)`.
  - `invert_phrase(..., axis_pitch=60, key="C major", diatonic=True)` -> `C4(60), A3(57), F3(53), C3(48)` (strictly diatonic in C major!).
  - `retrograde_phrase(...)` -> `C5(b4,4), G4(b12,2), E4(b14,1), C4(b15,1)` within 16 beats.
  - `scale_time_phrase(..., factor=0.5)` -> 2-bar phrase with `C4(b0,0.5), E4(b0.5,0.5), G4(b1,1), C5(b4,2)`.
- **POS-02 (Single-Node 4-Section Concat + Live Reorder + Cascade):**
  - Selecting `[Phrase A, Tail 1, Phrase A, Tail 2]` produces ONE `phrase.concat` node (`8b`), and editing its input list in place via `phrase.edit_derivation <id> inputs=A,Tail2,A,Tail1` updates both the concat node and any downstream `phrase.harmonize` / `phrase.transpose` node in `< 2 ms`, with 1-step Undo restoring the original order.
- **NEG-01 (Invalid Slice Bounds & Cyclic Input Edit):**
  - `slice_phrase(..., start_bar=3, end_bar=2)` raises `ValueError`.
  - `update_derivation_in_place(concat_id, ..., new_inputs={"phrases": [concat_id, other_id]})` raises `CycleError` without mutating graph state.
- **NEG-02 (Revolver Purity):**
  - Opening `view.lab` activates `view_mode == "lab"` via the Topbar `[ƒ Lab]` lens while keeping the Revolver Bar strictly to `Phrase | Voice | Take | Track | Mixer | Score`.
