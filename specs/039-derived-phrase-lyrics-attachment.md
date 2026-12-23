# SPEC-039 — Live Lyrics Attachment on Derived & Generated Phrases (`WRK-045`)

**Status:** Verified (shipped)

> Shared-seam contract spanning `core/procedural.py`, `engine/runner.py`, `ui/commands.py`, and `ui/gesso_app.py`.

## Problem

Every procedural / generated phrase (`phrase.arrange`, `phrase.concat`, `phrase.transpose`, `phrase.chords`, `phrase.euclidean`, `phrase.arpeggiate`, `phrase.slice`, `phrase.invert`, `phrase.retrograde`, `phrase.scale_time`, `phrase.voicing`, etc.) is immutable (`is_editable == False`) so its notes stay live-linked to upstream motifs and recipes.

Previously, typing lyrics in Phrase Editor on a derived phrase tried to mutate `phrase.payload["lyrics_text"]`, raising an immutable-node error unless the musician clicked `Thaw` (breaking the live DAG link). Meanwhile, `phrase.arrange` (`ƒ Lab`) always emitted `lyrics_text: ""` even when placed source phrases carried sung lyrics.

## Design Contract

### 1. Canonical DAG Representation (`lyrics` Input Slot)
- Any derived `phrase.*` node MAY carry an optional `origin.inputs["lyrics"] = (<text_node_id>,)` pointing to a `text` node (`role="lyrics"`).
- Inside `StudioRunner._eval_procedural_phrase_payload()`:
  - Source phrases passed into procedural ops resolve `lyrics_node_id` into `lyrics_text` via `_phrase_payload_with_lyrics(graph, node)` so downstream `arrange` / `concat` / `transpose` see live linked lyrics.
  - Before returning any computed `phrase.*` payload, if `inputs.get("lyrics")` is non-empty:
    - Validate `graph.get(lnid).kind == "text"`.
    - Set `payload["lyrics_node_id"] = lnid` and `payload["lyrics_text"] = lnode.as_text()`.
  - `_recompute_single_stale()` delegates ALL `orig.command.startswith("phrase.")` commands to `_eval_procedural_phrase_payload()`, guaranteeing 100% parity across create, in-place edit, stale recompute, and cascade refresh.
- Detaching lyrics (`inputs={"lyrics": ()}` or `None` in `update_procedural_phrase()`) removes `"lyrics"` from `origin.inputs`, clears `lyrics_node_id`, and restores auto-inherited/concatenated source lyrics.

### 2. Chronological Auto-Lyrics in `core/procedural.py::arrange_phrases()` (`G06` Pure Stdlib)
- When unmuted placed blocks have non-empty `lyrics_text`, `arrange_phrases()` collects them in chronological `(start_beat, block_index)` order, skipping empty tag-only lines (`[Chorus]`, `[Verse]`, etc.) and consecutive duplicate section headers cleanly (matching `concat_phrases()`).
- An explicit `origin.inputs["lyrics"]` `text` node cleanly overrides this auto-concatenated default without losing source-note provenance.

### 3. CommandBus Verbs (`ui/commands.py`)
- `lyrics.set <phrase_id> <text>`:
  - **Editable phrase:** existing behavior (edits linked editable `text` node if present, else `phrase.payload["lyrics_text"]`) + cascades instant CPU refresh to any stale downstream `phrase.*` nodes.
  - **Derived `phrase.*` node:**
    - If `lyrics_node_id` already points to an editable `text` node → updates that `text` node's `value` and cascades CPU recompute to stale downstream `phrase.*` nodes.
    - Otherwise → creates a new editable `text` node (`role="lyrics"`, `language=phrase.language`, `value=text`, `name=f"Lyrics: {disp}"`) and attaches it via `runner.update_procedural_phrase(g, pid, inputs={"lyrics": (ln.id,)})`.
- `lyrics.attach <phrase_id> <text_id|new|none>`:
  - `new`: creates an editable `text` (`role="lyrics"`) node pre-populated with the phrase's current lyrics and attaches it.
  - `none`: detaches `lyrics_node_id` (editable: strips `lyrics_node_id` preserving `lyrics_text`; derived: pops `origin.inputs["lyrics"]` and recomputes auto-inherited lyrics).
  - `<text_id>`: validates `kind == "text"` and cycle-safety, attaches to editable (`payload["lyrics_node_id"]`) or derived (`origin.inputs["lyrics"] = (tid,)`) phrase and cascades stale CPU phrases.
- `node.set <text_id> <text>` on any `text` node also cascades stale downstream `phrase.*` nodes so direct Text Editor edits update attached derived phrases immediately.

### 4. Phrase Editor UI (`ui/gesso_app.py`)
- Right Dock `Finnish Lyrics & Guard` adds a compact 22 px **Lyrics Source Strip** directly above `lyrics_area`:
  - `lyrics_source_sel` dropdown listing `Auto (inherited)` (derived) / `Inline` (editable) + all `role="lyrics"` `text` nodes (and any currently attached `text` node) as `¶ <Name>`.
  - Compact action button `btn_lyrics_source_act`: **`+ Text`** when unlinked (spawns & attaches a reusable `text` node), or **`× Auto`** / **`× Inline`** when linked (detaches cleanly).
- Typing directly into `lyrics_area` on a derived phrase requires zero extra clicks — it auto-creates and attaches a `text` node in the background while keeping all notes live-linked.

## Worked Examples

### POS-1: Typing Lyrics Directly onto a `ƒ Lab` (`phrase.arrange`) Composition
1. Musician builds `Board A` (`phrase.arrange`, `is_editable == False`) from `Motif 1` + `Motif 2`.
2. Selects `Board A` in Phrase Editor and types `"[Chorus]\nTuuli kulkee yli maan"`.
3. `lyrics.set <board_id> "[Chorus]\nTuuli kulkee yli maan"` creates editable `text` node `text_00XX` (`name="Lyrics: Board A"`, `role="lyrics"`) and attaches `origin.inputs["lyrics"] = ("text_00XX",)`.
4. `Board A` stays derived (`is_editable == False`), its notes still update live when `Motif 1` is edited, its `lyrics_text` stays `"[Chorus]\nTuuli kulkee yli maan"`, Partituuri engraves syllables under the notes, and vocal render (`Finnish Vocal`) sings the exact lyrics.
5. Editing `text_00XX` updates `Board A` immediately and marks downstream vocal `realization` takes `STALE`.

### POS-2: Auto-Inherited Chronological Lyrics in `phrase.arrange` + Detach Override
1. `Verse A` has lyrics `"Yö saapuu"` and `Verse B` has lyrics `"Valo nousee"`.
2. `Board` places `Verse B` at beat `16` and `Verse A` at beat `0` (`phrase.arrange`, no `lyrics` override).
3. `Board.payload["lyrics_text"]` automatically evaluates to `"Yö saapuu\nValo nousee"`.
4. Attaching a custom `text` node overrides it; running `lyrics.attach <board_id> none` restores `"Yö saapuu\nValo nousee"`.

### NEG-1: Invalid Target Kind or Cycle Rejection
1. `lyrics.attach <phrase_id> <voice_id>` raises `TypeError` (target must be `kind == "text"`).
2. `lyrics.attach <derived_phrase_id> <text_derived_from_same_phrase>` is rejected by `ProvenanceGraph.update_derivation_in_place()` cycle check (`CycleError`), leaving the graph unchanged.
