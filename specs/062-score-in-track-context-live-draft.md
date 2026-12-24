# SPEC-062: Live Multi-Lane Score Draft Injection Into Track Playback (`WRK-069`)

## Problem

When composing a multi-stave `score` (e.g. `02 Score` in `luonnos_2026-12-24_01`) that feeds into a song arrangement Track (`Main Arrangement` via `score.to_track`):
1. `▶ Score` plays only the isolated Score without pre-roll from preceding sections, without other Track backing lanes (vocals, drums, pads, automations), and without the real Mixer channel FX chains and Sends.
2. `▶ Track` / Zen `▶ Backing` plays the real arrangement and Mixer FX, but only plays already-rendered `realization` WAVs—requiring a slow `✦ → Track` (`Stem Synth` / `SVS`) render before hearing how Score edits sit in the full mix.

## Contract

### 1. Zero DAG Schema Changes
- Live Score Draft Injection is pure session/transport state—zero changes to `studio.json`, `core/kinds.py`, or `v1` golden fixture hashes.
- Offline `track.render` / `export.*` continue to render strictly from canonical DAG nodes (`realization` takes), never silently bouncing draft previews.

### 2. Anchor & Substitution Resolution (`resolve_score_draft_plan`)
Given target backing `track` (`_playback_track()`) and focal `score` (`_active_score()`):
- **Auto-Anchor (`bar_override is None`, default):**
  1. Find derived `score.to_track` track(s) `tr_sc` whose `origin.inputs["score"] == (score.id,)`.
  2. Walk `track`'s clip tree (including nested sub-tracks) for any placements of `tr_sc.id`.
  3. **If placed on `track`** (e.g., `track_0093` placed on `track_song` at `start_beat = 72.0`):
     - `mode = "substitute"`
     - `anchor_beats = tuple(sorted_unique_placement_beats)` (primary anchor = first beat, e.g. `72.0` → Bar 19)
     - `exclude_track_ids = frozenset({tr_sc.id, ...})` — during live `_sync_audio_for_track()`, clips originating inside `exclude_track_ids` are omitted so stale rendered takes of `tr_sc` never double against live draft audio, while **all other sections, backing lanes, reverb tails, automations, and Mixer FX remain intact**.
  4. **If NOT yet placed on `track`** (e.g., a brand-new `03 Score` before running `✦ → Track` or placing on `Main Arrangement`):
     - `mode = "inject"`
     - `anchor_beats = (default_end_beat,)` where `default_end_beat` is the next bar boundary after the end of `track`'s existing clips (or `0.0` if `track` has no clips).
     - `exclude_track_ids = frozenset()` (purely additive overlay on top of existing Track lanes).
- **Manual Bar Override (`bar_override: int >= 1`):**
  - `anchor_beat = (bar_override - 1) * track_bpb`
  - If `tr_sc` is placed at that exact beat (`abs(b - anchor_beat) < 1e-3`), substitute `tr_sc` there; otherwise inject additively at `anchor_beat` without mutating any existing Track clips.

### 3. Multi-Channel Live Draft Synthesis & Mixer Routing
When live Score Draft Injection is active during `_sync_audio_for_track()`:
- Iterate over active staves of `score` (honoring the Score's own per-staff `mute` / `solo` flags).
- Resolve each staff's Mixer channel key using the exact same `StudioRunner._resolve_mixer_channel_key(g, st.channel, st_label, voice)` used by `score.to_track`.
- Synthesize fast draft stereo PCM per staff:
  - `wasm_synth` voices: reuse `_render_wasm_preview_pcm()` (with warm LRU cache, trailing-silence trimming, and phrase-local `knob.*` curves).
  - Non-WASM voices (`stem_synth`, `finnish_svs`, `guide_synth`, or no voice): instant `render_notes_to_guide()`.
- Accumulate each staff's draft PCM into `ch_bufs[ch_key]` at `start_f = beat_to_frame(anchor_beat)` (honoring `TempoMap` when present, and extending `total_frames` / `max_end_frame` if the injected Score extends past the current Track duration).
- Tag `ch_clip_sigs[ch_key]` with the staff's live content signature `("score_draft", score.id, staff_id, phrase.content_hash, voice.content_hash, ksig, start_f)` so `_live_fx_cache` invalidates ONLY the channel(s) whose staff changed while other channels hit RAM cache in `< 1 ms`.
- Include the active draft plan + `_active_score_live_sig()` inside `_active_track_live_sig()` whenever draft injection is active so editing notes/knobs/mutes in Score Editor while Track Context plays triggers seamless off-thread live audio hot-swap (`flush_live_audio_sync`).

### 4. Pre-Roll, Synchronized Score Playhead & Controls
- **Pre-Roll:** Default `preroll_bars = 2` (configurable `0..4`). Clicking **`▶ Track @B<n>`** (`transport.play score_ctx`) enables live draft injection for the focal Score, resolves `anchor_beat`, seeks to `max(0.0, anchor_beat - preroll_bars * bpb)`, and starts `play_mode = "track"`.
- **Synchronized Score Playhead:** While `is_playing and play_mode == "track"` and live Score Draft Injection is active for the focal Score:
  - Compute `local_beat = track_beat - primary_anchor_beat`.
  - When `0.0 <= local_beat <= score_total_beats`, draw the live cyan playhead across the Score Sheet / Score Roll canvas and auto-scroll with `_follow_playhead_scroll()`.
  - When `local_beat < 0.0` (during pre-roll), show a crisp non-overlapping amber `PRE-ROLL -Nb` pill on the Score canvas header (never drawing an out-of-bounds playhead).
- **UI & CommandBus:**
  - Score Editor toolbar: compact `btn_play_score_in_track` (`▶ @B<n>` / `▶ Track @B<n>`, `⏳ Load`, `■ Stop`) alongside `▶ Score` and `✦ → Track` (zero overlap at `1219×686` and `1440×860`).
  - Zen Mode bottom transport bar (when focal node is `score`): compact `btn_zen_draft` (`⚡ Draft @B<n>` / `○ Draft`) toggle controlling whether Zen `▶ Backing` injects the live edited Score.
  - CommandBus:
    - `view.draft_inject [on|off|toggle] [bar=auto|<N>] [preroll=<0..8>]`
    - `transport.play score_ctx` (enables draft inject for active score and plays pinned Track from `anchor_beat - preroll`).

## Worked Examples

- **POS-01 (Auto-Substitute Linked Score Track + Pre-Roll):** `02 Score` (`score_0090`) is linked to `track_0093` placed on `track_song` at beat `72` (Bar 19). Editing a note in `phrase_0087` makes `realization_0098` stale. Running `transport.play score_ctx` (with `preroll=2`) resolves `mode="substitute"`, `anchor_beats=(72.0,)`, `exclude_track_ids={"track_0093"}`, seeks to beat `64` (Bar 17), plays `track_0080`'s real audio during beats `64..72`, and seamlessly injects live multi-channel draft audio of `02 Score` into `ch_piano`, `ch_cello`, and `ch_choir` (flowing through their real Mixer FX and `ch_room` send!) from beat `72..108`.
- **POS-02 (Additive Injection of Unplaced Score):** A new `score` with 2 staves (`piano`, `choir`) has NO `score.to_track` placement on `track_song`. Running `view.draft_inject on bar=1` and `transport.play track` resolves `mode="inject"`, `exclude_track_ids=frozenset()`, keeps all existing `track_song` clips audible, and mixes both live draft staves directly onto `ch_piano` and `ch_choir` starting at Bar 1.
- **POS-03 (Live Edit Hot-Swap & Synced Score Playhead):** While `play_mode == "track"` with draft injection active at beat `72`, `_build_transport_overlay()` draws NO ghost playhead during pre-roll (`beat = 68`, showing `PRE-ROLL`), draws the cyan playhead at `local_beat = 4.0` when `track_beat = 76.0`, and adding a note to a staff updates `_active_track_live_sig()` cleanly.
- **NEG-01 (Invalid Arguments Fail Closed):** `view.draft_inject bogus`, `view.draft_inject bar=0`, `view.draft_inject bar=-2`, and `view.draft_inject preroll=99` fail closed with clear `ValueError` without mutating session state.
- **NEG-02 (Disabled / Non-Score Isolation):** When `draft_inject` is OFF (or focal node is not a `score`), `_sync_audio_for_track()` produces bit-identical output to standard Track playback and never excludes any clips or draws a ghost Score playhead (`BUG-057` preserved).
