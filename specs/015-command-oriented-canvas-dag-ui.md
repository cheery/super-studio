# Spec 015: Command-Oriented Canvas-First DAG UI, Universal Node Context Menu & Mutable→Derived Replacement (`WRK-018`)

**Status:** Verified (shipped)

> **Status:** Verified (`2026-12-21`).
> **Depends on:** [specs/001-provenance-dag.md](001-provenance-dag.md), [specs/006-unified-nodes-clips-and-mixer.md](006-unified-nodes-clips-and-mixer.md), [specs/014-gesso-studio-ui-and-gestate-audio.md](014-gesso-studio-ui-and-gestate-audio.md), `~/gesso/specs/020-interactive-app-surface-and-headless-session.md`.

---

## 1. Problem & Vision

Live Wayland testing of Phase 2 (`python3 -m ui --gesso`) validated Gesso v3 + Gestate audio, while surfacing four high-leverage design improvements before porting Lenses 2/3/4:

1. **The DAG should be *present*, not banished to a separate "Provenance Graph" tab**: In the old 5-tab model, provenance felt like a secondary debug screen instead of the live studio itself. Moving to a **Canvas-First** layout (with an expandable Focused Editor sheet + live Upstream/Downstream Provenance Breadcrumb bar) lets Henri test-drive DAG-native composing directly on Wayland before committing to the remaining lenses.
2. **Universal Right-Click Node Context Menu**: Right-clicking *any* UI element that represents a DAG node — a number field (`#bpm`, `Seed`, fader/knob), `#key` badge, Phrase chip, Voice chip, Lyrics header, Take bar, or Canvas card — opens a single consistent **Node Context Menu** exposing what you can do with that node (`Name & Share`, `Bind to Existing`, `Derive & Replace`, `Thaw Editable Copy`, `Recompute`, `Detach`, `Focus in Canvas`, `Delete`), displaying the exact command next to every item.
3. **Symmetric `Mutable → Derived` Replacement (`graph.replace_node`)**: `core/graph.py` already supports `Derived → Mutable` via `thaw()`. Adding its exact inverse — atomically rewiring all downstream tags, structural payload references, and derivation inputs from a mutable node onto a derived node (with `CycleError` safety, atomic Undo, and transitive staleness) — lets a user start by typing a hand-edited number or melody and later upgrade it in place to a live formula (`bpm × 0.5`, `phrase.transpose(-12)`, `key.detect(phrase)`) without breaking downstream wiring.
4. **Command-Oriented UI & Replayable Transcripts (`ui/commands.py`)**: Every GUI gesture (clicking buttons, dragging/resizing notes, editing lyrics, right-click menu actions, transport, focus switches) compiles into a single typed, parseable 1-line command executed through one `CommandBus`. This produces deterministic `.ss` **GUI transcripts** (inspectable in a live Command Bar / Transcript drawer and replayable in headless tests) and clarifies every UI control to a single honest verb.
5. **Piano Roll Ergonomics (from Phase 2 Wayland dogfooding)**: Replace jumpy 2-row-per-wheel-event scrolling with a fractional wheel accumulator (smooth 1-row steps) and add explicit `−` / `+` horizontal zoom buttons in the Piano Roll header.

---

## 2. Core Contract (`core/graph.py` — Pure Python)

### 2.1 `ProvenanceGraph.replace_node(old_id, new_id, *, delete_old=False) -> Node`

Atomically rewires every reference to `old_id` across the entire graph to point to `new_id`:
- **Preconditions**:
  - Both `old_id` and `new_id` exist in the graph (`NodeNotFoundError` otherwise).
  - `old_node.kind == new_node.kind` (`ValidationError` otherwise).
  - `old_id != new_id` (no-op returning `new_node`).
  - Rewiring MUST NOT introduce a cycle (`CycleError`, checked before mutating any state).
- **Rewired edges (in one atomic Undo snapshot)**:
  1. **Named tags**: every tag bound to `old_id` is rebound to `new_id`.
  2. **Downstream structural refs** inside every node's payload (`lyrics_node_id`, `volume_node_id`, `pan_node_id`, `fx_chain_node_id`, `channel_ids`, `clips[].node_id`, `automations[].curve_node_id`, `sends[].target_channel_id`, `sends[].level_node_id`, etc.) are rewritten from `old_id` to `new_id`, preserving canonical schema normalization.
  3. **Downstream `Derivation.inputs`**: any `Derivation` listing `old_id` in its `inputs` replaces `old_id` with `new_id` while **keeping its recorded `input_hashes`** — so if `new_node.effective_content_hash != old_node.effective_content_hash`, every downstream derived node automatically becomes `STALE` cleanly!
  4. **`ThawOrigin`**: any thawed copy whose `source_node_id == old_id` updates to `new_id`.
  5. **Optional cleanup**: if `delete_old=True` and `old_id` now has zero remaining downstream dependents or tags, `old_id` is removed in the same Undo step.

### 2.2 Built-In Pure-Python Live Derivations (`engine/runner.py`)

To make `Mutable → Derived` immediately useful on day 1 (for both `Decimal` and `Phrase` nodes):
- **`decimal.transform`** (`op` in `{"scale", "offset"}`, `factor` / `delta`, `unit` inherited): derives a new immutable `decimal` node from an input `decimal` node (e.g., `half_bpm = decimal.transform(bpm, op="scale", factor=0.5)`). `StudioRunner.recompute_node` recomputes it automatically whenever the upstream decimal changes!
- **`phrase.transpose`** (`semitones: int` in `[-36..36]`): derives a new immutable `phrase` node shifting all note pitches by `semitones` (clamped to `[24..108]`) while keeping lyrics/timing synced. Recomputes automatically whenever the source phrase changes!

---

## 3. Command Language & Transcript Bus (`ui/commands.py`)

Every command serializes to a single canonical UTF-8 line (`verb arg1 arg2 key=val ...` with JSON-quoted strings when containing spaces/newlines):

| Category | Canonical Commands |
|---|---|
| **Nodes & DAG** | `node.set <id> <val>`, `node.rename <id> "<name>"`, `node.bind_tag <tag> <id>`, `node.replace <old_id> <new_id> [delete_old=false]`, `node.thaw <id>`, `node.detach <id>`, `node.recompute <id>`, `node.delete <id>` |
| **Live Derivations** | `decimal.derive <input_id> op=scale factor=0.5 [replace_id=<id>]`, `decimal.derive <input_id> op=offset delta=10 [replace_id=<id>]`, `phrase.transpose <phrase_id> semitones=-12 [replace_id=<id>]`, `key.detect <phrase_id> [bind=true]` |
| **Composer** | `phrase.create name="<name>" bars=4`, `note.add <phrase_id> beat=1.0 dur=0.5 pitch=69 vel=96`, `note.move <phrase_id> idx=0 beat=2.0 pitch=71`, `note.resize <phrase_id> idx=0 dur=1.5`, `note.delete <phrase_id> idx=0`, `lyrics.set <phrase_id> "<text>"` |
| **Engine & Graph** | `render.run <phrase_id> <voice_id> seed=42 [engine=guide_synth]`, `graph.refresh_stale [active_only=true]`, `graph.prune_unused` |
| **Transport & View** | `transport.play [melody\|realization]`, `transport.stop`, `view.canvas`, `view.focus <node_id>`, `view.zoom <px_per_beat>`, `view.toggle_hidden`, `history.undo`, `history.redo` |

### Transcript Invariants
- `CommandBus.execute(cmd_line)` parses, dispatches, records a `TranscriptEntry(seq, line, ok, summary)` on success/failure, and maintains human-readable Undo/Redo command labels.
- `CommandBus.export_transcript()` emits pure `.ss` lines (only successful mutating/state commands, skipping comments); `CommandBus.replay(text)` re-executes a transcript deterministically on any fresh project.

---

## 4. Canvas-First UI & Universal Node Context Menu (`ui/gesso_app.py`)

1. **Canvas-First Home (`view_mode == "canvas"`)**:
   - No separate `"5 · Provenance Graph"` tab! The live interactive `drape-core` DAG canvas IS the workspace (`camera_pan=True, camera_zoom=True, show_minimap=True`).
   - Clicking a card selects it; clicking **`Open Editor`** (or double-clicking a Phrase card / pressing `Enter`) switches to **`view_mode == "editor"`** (`camera_pan=False, camera_zoom=False`) while keeping a **Provenance Breadcrumb Bar** (`← Canvas · Upstream […] → [Active Node] → Downstream […]`) pinned at the top so the DAG stays constantly present and clickable.
2. **Universal Right-Click `NodeContextMenu`**:
   - Right-clicking ANY node surface (`#bpm`, `#key`, `Seed`, `Phrase` chip, `Voice` chip, `Lyrics` header, `Realization` bar, or selected DAG card) opens a floating screen-space menu (clipped within viewport bounds) showing the node's provenance status and kind-appropriate commands (`× 0.5 Derive & Replace`, `× 2 Derive & Replace`, `Transpose -12 & Replace`, `Name / Share`, `Bind Tag`, `Thaw Copy`, `Recompute`, `Focus in Canvas`, `Delete`), with the exact 1-line command displayed on the right of each row.
   - Clicking a menu item executes its command through `CommandBus` and closes the menu; clicking outside or pressing `Escape` closes it cleanly.
3. **Command Bar & Collapsible Transcript Drawer**:
   - Bottom-pinned command prompt (`:` or click to focus; type any command + `Enter`) plus a toggleable `Transcript (N)` drawer showing the most recent executed commands live.
4. **Piano Roll Smooth Scroll & Explicit Zoom Buttons**:
   - Fractional wheel accumulator (`_pr_scroll_accum`, 1 pitch row per `0.65` wheel units) prevents hyper-sensitive touchpad/wheel jumps.
   - Explicit `−` / `+` buttons in the Piano Roll header execute `view.zoom <px>` cleanly.

---

## 5. Worked Examples (POS & NEG — Mandatory Automated Verification)

### Example 1 (POS): `core/` `replace_node` (`Mutable → Derived`) & Automatic Stale Propagation
- Start with mutable `bpm` (`120`) bound to `#project.bpm`, and a derived `phrase_transposed` + downstream `realization`.
- Derive `bpm_half = decimal.transform(bpm, op="scale", factor=0.5)` (`60`), then call `graph.replace_node(old_id, derived_id)` on a mutable `Decimal` or `Phrase` referenced by a downstream `Derivation` and a named tag:
  - Tag now resolves to `derived_id`.
  - Downstream `Derivation.inputs` references `derived_id` and `graph.is_stale(downstream_id)` flips to `True`.
  - `graph.undo()` restores the exact pre-replace mutable wiring cleanly.

### Example 2 (NEG): `replace_node` Rejects Cycles & Kind Mismatch
- Attempting `graph.replace_node(bpm.id, bpm_half.id)` where `bpm_half` depends directly on `bpm` raises `CycleError` and leaves the graph completely unmodified!
- Attempting `graph.replace_node(bpm.id, key.id)` (`decimal` vs `text`) raises `ValidationError` cleanly.

### Example 3 (POS): Command Language Transcript Export & Deterministic Replay
- Execute a sequence of commands through `CommandBus` (`phrase.create`, `note.add`, `note.resize`, `lyrics.set`, `phrase.transpose ... replace_id=...`, `key.detect`).
- Export `.ss` transcript via `bus.export_transcript()` and replay it onto a fresh `StudioApp` project -> verify identical note pitches/durations, Finnish lyrics, derived phrase provenance, and detected key!

### Example 4 (POS): Headless Canvas-First UI, Universal Right-Click Context Menu, Piano Roll Zoom/Scroll & Golden PNGs
- In `gesso.HeadlessSession(studio.notebook, 1280, 720, software=True)`:
  1. Launch on **Canvas-First Home** (`view_mode == "canvas"`, `camera_pan == True`, `card_count >= 5`); capture `canvas_home.png`.
  2. Open Phrase Editor (`view.focus`), test fractional wheel scroll (tiny `dy=0.2` does NOT jump; accumulated `dy=0.8` moves exactly 1 pitch row) and click explicit `+` / `−` Zoom buttons (`pr_px_per_beat` changes cleanly).
  3. Right-click `#bpm` field -> `NodeContextMenu` opens on `bpm` node -> capture `node_context_menu.png` -> click `× 0.5 (Derive & Replace)` (using an independent base decimal or duplicating source first so no self-cycle occurs!) -> verify `#project.bpm` is now a **derived** `60` BPM node and the exact command appears in `studio.bus.transcript`!
  4. Right-click `Phrase` breadcrumb chip -> click `Transpose -12 & Replace` -> verify active phrase is replaced by a live derived `-12` semitone phrase!
  5. Type `node.set bpm 132` (after thawing) in the live **Command Bar** + `Enter` -> verify command executes and logs in the transcript drawer -> capture `focused_composer.png`!

---

## 6. Blind Spots

- **Canvas-First spatial ergonomics on real songs**: Headless PNGs confirm zero overlap and working context menus, but whether Canvas-First + Focused Editor feels smoother than tabs during real 3-minute songwriting requires Henri's hands-on Wayland dogfooding.
- **Right-click context menu discoverability**: Power users love right-clicking any number/node, but subtle visual affordances (hover border/tooltip) should be tuned based on live desktop feel.
