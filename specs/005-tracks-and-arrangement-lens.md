# Spec 005: Track Arrangement Nodes, Lossless Track Bounce & Dedicated Tracks Lens
- **Status:** approved (`WRK-008`)

## Problem & Scope

Super Studio can compose `Phrase`s and render individual audio clips (`Realization`s), but arranging multiple clips across time (e.g., Intro at bar 0, Verse at bar 4, Chorus at bar 8, repeating a clip twice on one timeline) requires a first-class **Track** abstraction — without reverting to DAW 1.0's mistake of forcing unfinished sketches into a giant tracklist inside the composer.

**Design:** A `track` is a native editable node kind in the Provenance DAG holding non-destructive clip placements referencing rendered audio nodes (`Realization`s). Tracks live in their own dedicated **Lens 2: Tracks & Arrangement**, can be played directly in the browser just like an audio clip (with Spacebar + sweeping playhead), and can be bounced into an immutable derived `Realization` (`command="track.bounce"`) that participates in `stale` propagation, `Refresh All Stale`, Mixer channel assignment, and even nested submix tracks.

**Scope:**
- `core/kinds.py`: Register built-in `"track"` kind (`name`, `length_bars`, `clips`: `[{clip_id, realization_id, start_beat, gain_db, trim_start_sec, trim_end_sec?, label}]`).
- `engine/runner.py`: Implement lossless 48 kHz stereo `bounce_track(graph, track_id)` deriving an immutable `Realization` (`command="track.bounce"`, `inputs={"track": track_id, "clips": [...unique realization IDs...], "bpm": ...}`) with pre-bounce idempotent cache hit, soft fade edges (`5 ms` anti-click), peak-safe summing, and full support inside `recompute_node()` / `recompute_all_stale()`!
- `ui/server.py`: Add `POST /api/commands/bounce-track`, plus seed starter `track` nodes (`track_piano`, `track_vocal`) in `build_starter_graph()`.
- `ui/static/{index.html,styles.css,app.js}`: Add dedicated **`2 · Tracks & Arrangement`** lens (shifting Provenance Graph to `3` and Mixer & FX to `4`, shortcuts `1/2/3/4`):
  - Clip palette listing all rendered `Realization`s (click `+ Place on Track` at desired bar/beat, or place directly on the timeline);
  - Multi-track horizontal timeline with bar/beat grid, colored clip blocks showing actual clip duration in beats, horizontal drag-to-reposition (0.5-beat snap, auto-saved with zero loss), click-to-select & delete/gain-adjust;
  - Direct **Play Track (Space)** and **Play All Tracks** live WebAudio playback with sweeping cyan playhead + 1-click **Bounce Track → Audio Clip** (`Realization`)!

**Explicit Non-Goals:** Time-stretching/pitch-shifting audio clips during bounce, destructive audio editing, or cluttering Lens 1 (`Composer & Lyrics`) with a tracklist.

## Contracts & Invariants

- **TRK-1 (Non-Destructive Clip References):** A `track` node stores `realization_id` references + beat-domain `start_beat`, `gain_db`, and optional `trim_start_sec`/`trim_end_sec` (never duplicating WAV bytes). Placing the same `realization_id` multiple times on one track is valid and deduplicated in `Derivation.inputs["clips"]`.
- **TRK-2 (Transitive Provenance Across Track Bounces):** Bouncing a `track` derives an immutable `Realization` whose `inputs` include `track`, `bpm` (from `#project.bpm`), and every referenced `realization_id` in `clips`. Editing an upstream `Phrase`, `Voice`, `#project.bpm`, or moving a clip on the `Track` immediately marks the bounced `Realization` `is_stale == True`, and `recompute_all_stale()` re-renders upstream clips BEFORE re-bouncing the track!
- **TRK-3 (Empty Track Guard):** Bouncing a `track` with zero clips (or referencing a missing/non-realization node) raises `ValueError` / `MissingNodeError` cleanly.
- **TRK-4 (Playable Just Like a Clip):** Both in-browser live multi-clip WebAudio playback (`▶ Play Track` / `Space`) and bounced `Realization` WAV playback work identically, and a bounced track can be assigned directly to a `MixChannel` or placed as a clip on another `Track`.

## Worked Examples (Graduate Directly into `tests/test_tracks.py`)

- **POS-01 (Place Same Clip Twice + Bounce + Exact Timing & Idempotency):**
  Render a 1-bar guide clip (`2.0 s` at 120 BPM) -> create a `track` placing that clip at `start_beat=0` and `start_beat=4` (`2.0 s` offset) -> `bounce_track()` produces a `4.0 s` 48 kHz stereo WAV (`Realization`) with audio energy in both `[0..2s]` and `[2..4s]`. Calling `bounce_track()` again returns `cache_hit == True` (0 redundant bounces).
- **POS-02 (End-to-End Transitive Stale Propagation & Topological Recompute):**
  After POS-01, edit 1 note in the upstream `Phrase` -> BOTH the clip `Realization` AND the bounced `Track` `Realization` flip `is_stale == True`. Calling `runner.recompute_all_stale(g)` refreshes the clip FIRST and re-bounces the track SECOND, producing a fresh WAV hash and zero stale nodes!
- **POS-03 (HTTP API `POST /api/commands/bounce-track` + Delete/Undo Safety):**
  Create a `track` via `POST /api/nodes`, place a rendered clip, call `POST /api/commands/bounce-track` -> returns HTTP `200`, valid `audio_url` serving RIFF WAV bytes, and `cache_hit == True` on repeat call. Moving the clip via `PUT /api/nodes/<track_id>` marks the bounced realization stale; `POST /api/commands/recompute-all` refreshes it cleanly.
- **NEG-01 (Empty Track Bounce Rejected):**
  Calling `bounce_track()` (or `POST /api/commands/bounce-track`) on a `track` with `clips=[]` raises `ValueError` (HTTP `400`).
- **NEG-02 (Invalid Trim / Negative Start Beat Rejected):**
  Creating a `track` with `start_beat < 0` or `trim_end_sec <= trim_start_sec` raises `PayloadValidationError`.

## Blind Spots

- Unit tests verify exact sample timing, energy envelopes, transitive staleness, and HTTP API contracts, while live drag-and-drop feel and multi-clip WebAudio sync across speakers require interactive browser testing.
