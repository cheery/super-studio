# SPEC-030: Live External Project Sync & Smooth Hot-Reload (`WRK-035`)

**Status:** Verified (shipped)

> Shared seam across `core/graph.py` (`ProvenanceGraph.apply_external_snapshot`), `ui/server.py` (`StudioApp` disk-change detection & race protection), `ui/commands.py` (`project.reload`), and `ui/gesso_app.py` (background watcher, drag deferral, viewport/selection preservation, live audio hot-swap, and thread-safe `push_update`).

## Motivation

When an AI assistant, generator script (`tools/generate_*.py`), or collaborator edits a project's `studio.json` (and writes new blobs to `audio/`) while Super Studio is already open on that project, the open editor previously kept its stale in-memory `ProvenanceGraph` until restarted — and any accidental click would overwrite the external edits.

Users want to keep Super Studio open while another actor edits or renders the song, watching notes, clips, mixer changes, and rendered takes flow smoothly into the open editor (and into active live playback!) without losing viewport position, crashing mid-write, or fighting active mouse drags.

## Invariants

1. **Zero Self-Reload Churn**: Local saves via `StudioApp._save()` record `(st_mtime_ns, st_size, st_ino)`, `disk_sha256`, and monotonic `_save_gen` inside `StudioApp._lock` so local edits never trigger a redundant reload.
2. **Off-Lock Parse + Race Protection**: Disk reads and JSON parsing happen *outside* `StudioApp._lock`. Before committing a parsed external graph, `StudioApp` verifies `_save_gen` did not advance during parsing; if a local save occurred concurrently, the stale external parse is discarded.
3. **Partial-Write Safety**: Truncated, empty, or invalid JSON on disk (from a non-atomic external writer) never crashes, never mutates the in-memory graph, and never advances `_last_disk_stat`, so the next poll cleanly picks up the completed write.
4. **Undoable In-Place Swap**: `ProvenanceGraph.apply_external_snapshot(other, record_undo=True)` swaps `_nodes`, `_tags`, and `_counter` in-place (preserving object identity and incrementing `graph.version` in `O(1)`), pushing the prior state onto `_undo_stack` so `Ctrl+Z` can undo an external edit. Identical graph state is a complete no-op (`has_changes == False`, zero undo churn).
5. **Drag & Local-Render Deferral**: `GessoStudioApp` defers external reload while any interactive mouse drag (`_pr_drag`, `_tr_drag`, `_curve_drag`, `_mixer_drag`, scrollbar/marquee drags) or local background render (`render_busy`) is active, applying smoothly on the next poll once idle.
6. **Smooth Viewport, Selection & Live Audio Continuity**:
   - Preserve `view_mode`, `focal_node_id`, `selection_by_kind`, Piano Roll scroll/zoom, and Track scroll/zoom whenever the focused node still exists.
   - Gracefully clamp/prune out-of-range `selected_note_indices`, deleted `_tr_selected_clip_ids` / `_tr_selected_auto_ids`, deleted `_context_menu` targets, and stale transient edit buffers (`_val_edit_node_id`, `_voice_ref_node_id`).
   - Call `_sync_live_audio_if_needed(verb="external.reload", from_worker=True)` so active Phrase, Track, or Take playback hot-swaps new notes, clips, takes, and mixer controls while preserving playhead position.
   - Serialize `_render_studio()` and background `notebook.push_update()` under `self.controller._lock` (strictly outer to `_q_lock`, zero deadlock).

## Worked Examples

### POS-1: External note & take edit flows into open editor + live playback
- `GessoStudioApp` is open on `proj/` viewing `phrase_piano` with `play_mode="melody"` playing at frame 12000.
- External script loads `proj/studio.json`, appends a note to `phrase_piano`, writes a new `realization` + `audio/<sha>.wav`, and atomically saves `proj/studio.json`.
- Watcher detects changed `(mtime_ns, size, ino)` → parses off-lock → applies snapshot → returns `ExternalSyncDiff(added=("realization_0001",), updated=("phrase_piano",), removed=(), tags_changed=())`.
- `focal_node_id` stays `"phrase_piano"`, Piano Roll scroll/zoom stay unchanged, live audio hot-swaps with `preserve_position=True`, `status_message` becomes `"Synced"`, toast shows concise summary, and `Ctrl+Z` restores the pre-sync graph.

### POS-2: External Track clip & mixer edit updates live Track playback
- `GessoStudioApp` is playing a `track` (`play_mode="track"`).
- External script updates channel gain/pan and adds a new clip to the track in `studio.json`.
- Sync updates both the rendered track scene (`_sync_audio_for_track(preserve_position=True)`) and live C mixer controls (`_push_mixer_controls_to_live_audio()`).

### NEG-1: Local edit never triggers false self-reload
- User executes `note.add phrase_piano 0 1 60 96` in `GessoStudioApp`.
- `StudioApp._save()` updates `_last_disk_stat`, `_last_disk_sha`, and `_save_gen`.
- Subsequent `sync_external_changes()` sees identical stat and returns `None` (no reload, no extra undo entry).

### NEG-2: Truncated external JSON & mid-drag deferral
- While `_pr_drag` is active, an external script writes a valid updated `studio.json`: `sync_external_changes()` returns `None` (deferred); once `_pr_drag = None`, the next poll applies the update cleanly.
- If an external writer leaves truncated `"{bad json"` on disk, `sync_external_changes()` catches the error, keeps the live graph intact, and succeeds automatically once the writer finishes writing valid JSON.

### NEG-3: Deleted focal node & out-of-range note selection
- User has `focal_node_id="phrase_extra"` and `selected_note_indices={0, 5}`.
- External edit deletes `phrase_extra` and shrinks `phrase_piano` to 2 notes.
- Reload falls back cleanly to an existing node via `_ensure_selections()` and clamps note indices with zero exception.
