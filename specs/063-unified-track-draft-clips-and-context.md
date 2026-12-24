# SPEC-063: Unified Track Composition — Direct Draft `(phrase, voice)` Clips, Revolver Track-Context Ghosts, Track `Timeline | Roll | Sheet` Views & Retiring `♬ Score` (`WRK-070`)

## Problem

Maintaining `score` as a separate primary Revolver node kind duplicated `track`'s multi-instrument timeline (phrases, voices, channels, start beats) and forced a 5-hop workflow (`Phrases → Score → score.to_track → Sub-Track → Main Arrangement`). Meanwhile, composers editing a `phrase` could not see all contexts where that phrase plays on the Revolver's active `track` (sibling instruments as ghost notes, or instant in-track preview), and `track` clips could not hold unrendered draft `(phrase, voice)` sketches directly.

## Contract

### 1. Canonical Draft `(phrase, voice)` Clips on `track` (`core/kinds.py`)
- Extend `track.clips[]` normalization with optional `voice_node_id: str` (**omitted when empty**, guaranteeing **zero** `v1` golden-fixture content-hash drift!).
- A clip whose `source_node_id` resolves to a `phrase` node is a **Live Draft Clip** played by `voice_node_id` (falling back to default voice / guide synth when empty).
- `extract_structural_refs("track", payload)` includes non-empty `voice_node_id`, and `rewrite_structural_refs("track", ...)` rewrites `voice_node_id` cleanly.
- `StudioRunner.flatten_track()` (`engine/runner_mix.py`) supports `src.kind == "phrase"` alongside `"realization"` and nested `"track"`, emitting flat clip dicts with `clip_kind="draft_phrase"`, `phrase_id`, `voice_id`, `realization_id=""`, `track_id`, `clip_id`, `channel`, `start_beat`, `gain_db`, and `label`.
- Offline `track.render` (`_synthesize_arrangement`) synthesizes any unfrozen `draft_phrase` clips transparently via fast/canonical rendering so bounces never fail on tracks containing draft clips.
- `track.add_clip <track_id> <source_id> ... [voice=<voice_id>]` accepts `realization`, `track`, OR `phrase` source nodes.
- `track.freeze_drafts <track_id> [seed=42] [engine=...] [async=true|false]` renders all `draft_phrase` clips on `<track_id>` into canonical `realization` nodes and replaces each clip's `source_node_id` (clearing `voice_node_id`) in 1 atomic Undo step.

### 2. Pure Track-Context Resolver (`core/track_context.py`, `G06` Pure Stdlib)
- Zero imports from `ui/`, `torch`, `numpy`, or `engine/`.
- `extract_track_phrase_events(graph, track_id) -> list[TrackPhraseEvent]`: recursively walks `track_id` (including nested tracks, honoring lane mute/solo) and resolves every clip into a `TrackPhraseEvent` (`clip_id`, `track_id`, `lane_id`, `channel`, `start_beat`, `dur_beats`, `phrase_id`, `voice_id`, `realization_id`, `is_draft`, `is_stale`, `label`).
- `find_phrase_contexts_in_track(graph, track_id, phrase_id) -> list[PhraseTrackContext]`: returns every beat occurrence where `phrase_id` plays on `track_id` (both via direct draft clips and via rendered takes/nested tracks), along with all overlapping sibling `TrackPhraseEvent`s on other lanes/channels and their relative beat offsets (`sibling.start_beat - occ.start_beat`).
- `project_track_staves(graph, track_id) -> list[ProjectedTrackStaff]`: projects the Track's phrase-bearing lanes into ordered multi-stave rows (with auto clef from pitch register) for Track `Roll`, Track `Sheet`, and Track MusicXML/PDF export.

### 3. Live Track Audio & Phrase Live Draft Substitution (`ui/gesso/audio.py`, `ui/gesso/track_compose.py`)
- `_sync_audio_for_track()` and `_active_track_live_sig()` synthesize `draft_phrase` clips live via fast draft audio (WASM LRU preview with phrase `knob.*` curves for `wasm_synth`, or instant `render_notes_to_guide()`), routing each clip through its real Mixer channel FX, Sends, Pan, Gain, Automation, and Tempo Map.
- **Live Phrase-In-Track Preview (`transport.play phrase_ctx`):** When editing a `phrase` with a Revolver Track context occurrence `@ B<n>` (or when editing in Track `Roll`/`Sheet` mode), stale rendered takes referencing the actively edited `phrase` (or any stale take on the Track when live draft mode is ON) are substituted live with fast draft audio on their real Mixer channels, with 2-bar pre-roll (`max(0, occ.start_beat - 2*bpb)`).

### 4. Unified UI (`ui/gesso/track_compose.py`, `track_mixer.py`, `phrase_score.py`, `chrome.py`)
- **Revolver Bar:** Remove `♬ Score` from the primary 5-chamber Revolver (`♪ Phrase | ◈ Voice | ◉ Take | ▤ Track | ⊞ Mixer`). Keep `score` nodes 100% readable in `core/kinds.py`, Outliner (shown only when legacy `score` nodes exist in the project), and `view.focus <score_id>` for full backwards compatibility.
- **Track Editor `Timeline | Roll | Sheet` Switcher (`tr_view_tabs`, `view.track_mode`):**
  - **Timeline:** Shows Draft Clips with distinct teal `✎` styling + `✦ Freeze (N)` button when drafts exist; DAG Outliner green `+` on Phrases places a Draft Clip `(phrase + active voice)` onto the selected Track lane.
  - **Roll:** Multi-instrument Piano Roll directly over the active Track's `TrackPhraseEvent`s — Left Lane Rail (`ED`, `M`, `S`, `◉` ghost toggles, `+ Draft`), translucent colored ghost notes for all other lanes, `Alt+Click` ghost or rail click to switch editable phrase/clip, full Undo/Redo note editing at exact Track beat offsets, and live cyan Track playhead!
  - **Sheet:** Multi-stave engraved Partituuri projected directly from the active Track's lanes (`project_track_staves`), plus `export.musicxml` / `export.pdf` accepting `track` nodes directly!
- **Phrase Editor Revolver Track Context Strip:**
  - Compact `Ctx: @B<n>` occurrence cycler (`view.phrase_context`), `◉ Trk Ghosts` toggle, and `▶ In Trk` pre-roll play button right in the Phrase Editor header.
  - Shows sibling Track lanes playing at that occurrence as color-coded ghost notes (`Alt+Click` ghost jumps straight to edit that sibling Phrase at the same Track context!).

## Worked Examples

- **POS-01 (Direct Draft `(phrase, voice)` Clips & Freeze):** Adding `phrase_piano` with `voice=voice_piano` directly onto `track_song` via `track.add_clip track_song phrase_piano lane=lane_piano channel=piano beat=0 voice=voice_piano` produces audible live Track audio routed through `ch_piano` FX + sends, updates live when notes are edited, exports cleanly via `track.render`, and `track.freeze_drafts track_song` converts the draft clip into a canonical `realization` clip in 1 Undo step with `voice_node_id` removed.
- **POS-02 (Multi-Occurrence Phrase Context Discovery):** When `phrase_piano` is placed on `track_song` at Bar 1 (alongside `phrase_bass`) and again at Bar 9 (alongside `phrase_choir`), `find_phrase_contexts_in_track(g, "track_song", "phrase_piano")` returns 2 contexts (`B1` with `phrase_bass` ghost; `B9` with `phrase_choir` ghost). Switching `view.phrase_context` flips the visible ghost notes and `▶ In Trk` pre-roll target cleanly.
- **POS-03 (Track `Timeline | Roll | Sheet` & Track PDF/MusicXML Export):** Switching `view.track_mode roll` renders all Track lanes with editable notes + ghost notes + live Track playhead; adding a note at Track beat `17` on a clip starting at beat `16` commits canonical `start_beat=1` onto that clip's underlying `phrase`; switching `view.track_mode sheet` engraves the multi-stave Track score; and `export.musicxml track_song` / `export.pdf track_song` succeed with valid multi-part notation.
- **POS-04 (Revolver Cleanup + Legacy Compatibility):** The Revolver bar contains exactly 5 chambers (`phrase`, `voice`, `realization`, `track`, `mix_board`, zero `revolver:score`), while legacy `score` nodes in `luonnos_2026-12-24_01` remain readable, editable via `view.focus`, and automatically discovered inside `Main Arrangement` by `extract_track_phrase_events`.
- **NEG-01 (Invalid Mode / Draft Freeze Validation):** `view.track_mode bogus`, `view.phrase_context -1`, and `track.add_clip track_song mix_master` fail closed with clear errors without mutating state.
- **NEG-02 (Zero `v1` Golden Hash Drift):** Normalizing existing `v1` track payloads (without `voice_node_id`) yields bit-identical JSON and content hashes.
