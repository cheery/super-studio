# SPEC-088 — Collapsible Top Track Chord Lane (`♫ Chords`), Live Harmony Audition & Full-Track Roll Mask + Lock

- **Status:** Draft → Implementing (`WRK-096`)
- **Owner:** Core + Engine + CommandBus + Gesso Track Timeline & Track Roll
- **Depends on:** `SPEC-063` (Unified Track Composition / Track Roll), `SPEC-081` (Functional Harmony & 5-Color Tone Roles), `SPEC-037` (Phrase Mask & Lock)

## 1. Problem Statement

When arranging multi-instrument songs (6–12 lanes) across modal sections (e.g. `E Phrygian → D Dorian` or `A Mixolydian → A Minor`), musicians currently only have per-Phrase harmonic masks inside the single-Phrase Editor. At the Track level:
1. There is no dedicated top **Chord Lane** where harmony phrases (`00 Harmony`, `01 Harmony`, `♫ Chd` outputs, or played chord phrases) can be pasted/arranged as lightweight guide clips without polluting the Mixer or freezing into audio takes.
2. When scrolling through 9+ instrument lanes in Track Timeline, harmony reference clips scroll out of sight unless pinned to the top edge and collapsible into a slim chord ribbon.
3. Musicians want optional **live playback audition** of the Chord Lane so they can hear the harmony while playing or improvising melodies on a MIDI keyboard, without that guide ever leaking into offline bounce/export (`Master Mix`).
4. In **Track Roll (`Timeline | Roll | Sheet`)**, there is no song-wide Chord Strip, 5-color Tone-Role shading (`Root / Chord Tone / Modal Color ◆ / Tension ▲ / Outside ○`), or **`Lock` / `Free`** enforcement across all instrument lanes.

## 2. Canonical Data Model (Zero `v1` Hash Drift)

### 2.1 Chord Lane Schema (`core/kinds.py` + `core/track_harmony.py`)
A lane entry in `track.payload["lanes"]` is recognized as a Chord Lane by `is_chord_lane(lane)`:
- `lane.get("role") == "chords"` OR `lane.get("lane_id") == "lane_chords"` OR `lane.get("default_channel") == "chords"`.

Optional normalized fields added to `track.payload["lanes"][i]` in `core/kinds.py::_normalize_track`:
- `"role": "chords"` — preserved ONLY when set (valid values: `"chords"`). Omitted on all normal lanes -> **zero `v1` hash drift** on existing graphs.
- `"collapsed": True` — preserved ONLY when truthy (default `False` omitted).
- `"audition": True` — preserved ONLY when truthy (default `False` omitted).

Canonical default Chord Lane created by `track.add_chord_lane`:
```python
{
    "lane_id": "lane_chords",
    "label": "Chords",
    "default_channel": "chords",
    "role": "chords",
    "audition": True,  # optional; omitted when False
}
```
Inserted at index `0` of `track.lanes`. Never creates a `mix_channel` on `Master Mix`.

### 2.2 Chord Lane Clips
- Phrases placed on a Chord Lane (`track.add_clip <track_id> <phrase_id> lane=lane_chords ...`) are stored as lightweight `draft_phrase` clips with `channel="chords"` and **no `voice_node_id`** (never auto-attaching a default Voice, never queued for render).
- `engine/runner_mix.py::freeze_draft_clips()` MUST skip clips belonging to a Chord Lane.
- `GessoTrackComposeMixin._track_draft_clip_count()` MUST exclude Chord Lane clips so `✦ Freeze (N)` counts only real instrument drafts.

## 3. Pure-Stdlib Full-Track Harmony Solver (`core/track_harmony.py`)

`G06-core-boundary` clean (stdlib + `core.*` only):
- `is_chord_lane(lane) -> bool`
- `find_chord_lane(track) -> dict[str, Any] | None`
- `TrackChordSpan(start_beat, end_beat, pitches, pcs, root_pc, chord_symbol, key_str, clip_id, phrase_id)`
- `extract_clip_chord_labels(phrase, *, default_key="C major") -> list[tuple[float, float, str]]`
- `extract_track_harmony_spans(graph, track_id, *, source_lane_id="", default_key="C major", bpm=120.0) -> list[TrackChordSpan]`
  - When `source_lane_id == ""`: automatically uses `find_chord_lane(track)` if present (else returns `[]`).
  - When `source_lane_id` names any lane on `track`: extracts harmony spans from all phrase-backed clips (`draft_phrase` or `realization` resolving to upstream `phrase`) on that lane, shifting by `clip.start_beat` and resolving local keys (`phrase.key_changes`, `phrase.origin.params["key_override"]`, or `default_key`).
  - Splits overlapping clips at exact beat boundaries and unions simultaneous pitch classes cleanly.
- `resolve_track_harmony_at_beat(spans, beat) -> TrackChordSpan | None`
- `track_harmony_is_allowed(spans, beat, pitch) -> bool`
  - Returns `True` if `spans` is empty OR `beat` falls outside every chord span (so unannotated sections never deadlock editing).
  - Inside an active `TrackChordSpan`, returns `(pitch % 12) in span.pcs`.
- `track_harmony_max_dur(spans, beat, pitch, desired_dur) -> float`
  - Clamps `desired_dur` cleanly at the start of the first subsequent `TrackChordSpan` that forbids `pitch % 12` (minimum `0.25` beats).
- `track_harmony_nearest_pitch(spans, beat, pitch) -> int`

## 4. Offline Silence vs. Live Playback Audition

1. **Offline Bounce & Export (`engine/runner_mix.py::flatten_track`):**
   - Chord Lane clips are ALWAYS excluded from `flatten_track()` (`include_chord_lanes=False`), and Chord Lanes NEVER participate in normal-lane `solo` silencing (`any_lane_solo`).
   - Result: offline `render_track_against_mixer`, `bounce_mix_board`, and `export.master` have **zero** chord guide bleed and **zero** `"unmapped channel 'chords'"` warnings, even when `lane["audition"] == True`.
2. **Live Studio Playback (`ui/gesso/audio.py` + `ui/gesso/track_chords.py`):**
   - When the active Track has a Chord Lane with `audition=True` and `not mute`, `_inject_live_draft_buffers()` synthesizes a warm, gentle stereo chord guide (`-11 dB` pad/EP via `render_notes_to_guide`) into internal channel `"__chord_audition__"`, mixed cleanly into the live playback scene without needing any Mixer channel.
   - Works even on a fresh Track containing ONLY Chord Lane clips so the musician can press `▶ Track` and improvise melodies on a MIDI keyboard over the chords!
   - Toggling `♪` (`track.update_lane <tid> lane_id=lane_chords audition=true|false`) updates `_active_track_live_sig()` and hot-swaps live audio immediately without stopping playback.

## 5. CommandBus Verbs (Fail-Closed, 1-Step Undo)

- `track.add_chord_lane <track_id> [audition=true|false] [collapsed=true|false]`
  - Idempotent: creates & pins `lane_chords` at index `0` if absent, or updates `audition`/`collapsed` if already present; 1-step Undo.
- `track.update_lane <track_id> lane_id=<lid> ... [collapsed=true|false] [audition=true|false]`
  - Extends existing verb with `collapsed` & `audition` toggles (1-step Undo).
- `view.track_harmony [source=auto|off|<lane_id>] [lock=true|false|toggle]`
  - Configures Track Roll harmony mask source and `Lock`/`Free` state cleanly via CommandBus.

## 6. UI / UX Layout (`Track Timeline` & `Track Roll`)

1. **Track Toolbar:**
   - Adds crisp teal **`+ Chords`** button (`btn_tr_add_chords`) right beside `+ Inst` when the Track does not yet have a Chord Lane (and hides it once added, keeping toolbar uncluttered).
2. **Track Timeline — Pinned & Collapsible Top Chord Lane:**
   - Always pinned directly under the Bar/Meter Ruler (`ruler_top + TR_RULER_H`); normal lanes scroll vertically strictly below it.
   - **Expanded (`54 px`):** Header shows `▾ ♫ Chords`, glowing emerald/slate **`♪`** audition toggle pill, and **`+`** quick-place button (places active phrase at next free beat); body shows harmony phrase clips with crisp inline detected chord badges (`Em | F | Dm | G`), full drag/select/copy/paste/delete support.
   - **Collapsed (`26 px`):** Header shrinks to a 1-row bar (`▸ ♫ Chords` + `♪` pill); body renders a sleek continuous **Chord Ribbon** (`Em | F | Dm | G …`) synced 1:1 with `tr_left_beat` & `tr_px_per_beat`.
3. **Track Roll (`Timeline | Roll | Sheet`) — Song-Wide Harmony Strip + 5-Color Tone-Role Shading + `Lock`:**
   - Top **Harmony Strip (`24 px`)** right beneath the Track Roll bar ruler:
     - Left cluster: Mask Source selector (`Auto (♫ Chords)` / `Off` / any lane), **`Lock` / `Free`** pill, **`♪`** audition pill (or **`+ Chords`** if absent).
     - Timeline strip: displays every `TrackChordSpan` as color-coded chord blocks (`Em`, `F`, `Dm`, `G` + local key pill on modulations).
   - Grid shading: paints exact 5-color Tone-Role backgrounds (`Root`, `Chord Tone`, `Modal Color ◆`, `Tension ▲`, `Outside ○`) per `TrackChordSpan` across the entire song, plus role badges on active-staff notes and a compact footer legend (`● Chd  ◆ Col  ▲ Ten  ○ Out`).
   - `Lock` enforcement: when `Lock` is active, clicking a non-chord pitch inside a chord span blocks placement with a clear toast (`"Blocked by Track Harmony Lock (<sym>) — click Free or a highlighted row"`), and clamps note duration at conflicting chord boundaries.

## 7. Worked Examples (`POS` / `NEG`)

### `POS-1`: Add Chord Lane, Paste 2 Modal Harmony Phrases, Extract Song-Wide Spans
- `track.add_chord_lane track_song audition=true` → inserts `lane_chords` (`role="chords"`, `audition=True`) at `lanes[0]`, zero new Mixer channels.
- Place `phrase_phryg` (`Em | F`, 8b @ beat 0) and `phrase_dorian` (`Dm | G`, 8b @ beat 8, `key_override="D dorian"`) on `lane_chords`.
- `extract_track_harmony_spans(g, "track_song", default_key="E phrygian")` returns 4 spans:
  - `[0, 4)` `Em` (`E phrygian`), `[4, 8)` `F` (`E phrygian`), `[8, 12)` `Dm` (`D dorian`), `[12, 16)` `G` (`D dorian`).
- `track_harmony_is_allowed(spans, 1.0, 64)` (`E4` in `Em`) → `True`; `track_harmony_is_allowed(spans, 1.0, 65)` (`F4` in `Em`) → `False`; `track_harmony_is_allowed(spans, 5.0, 65)` (`F4` in `F`) → `True`.
- `track_harmony_is_allowed(spans, 20.0, 66)` (empty gap after beat 16) → `True`.

### `POS-2`: Live Audition Plays Soft Chords While Offline Bounce Stays 100% Silent
- With `lane_chords` having `audition=True` and 1 harmony clip (and 0 instrument clips):
  - `render_track_against_mixer(g, "track_song", "mix_main")` → silent audio (`peak == 0.0`), `unmapped == ()`, zero `"chords"` warnings!
  - `freeze_draft_clips(g, "track_song")` → skips `lane_chords` clip (`frozen_ids == []`).
  - Live playback `_prepare_live_track_audio()` injects non-silent stereo `"__chord_audition__"` (`peak > 0.01`, peak `< 0.5`) so the user can jam melodies on MIDI over the chords!

### `POS-3`: Collapse / Expand & Fallback Instrument Lane Mask
- `track.update_lane track_song lane_id=lane_chords collapsed=true` → Chord Lane collapses to `26 px` ribbon in Track Timeline while Track Roll Harmony Strip & Lock continue working identically.
- On a legacy track with no Chord Lane but a `Pad` lane containing a rendered `realization` of a chord phrase, `extract_track_harmony_spans(g, tid, source_lane_id="lane_pad")` extracts full-track chord spans from the rendered take's upstream `phrase`!

### `NEG-1`: Reject Invalid Role / Derived Track Mutation / Bad Mask Source
- `track.add_chord_lane` on a derived/immutable track raises `ImmutableNodeError`.
- `_normalize_track` rejects invalid `lane["role"]` values (e.g. `role="banana"` → `PayloadValidationError`).
- `view.track_harmony source=nonexistent_lane` raises `LookupError` (fail-closed).
- `track.add_chord_lane` called twice on the same track never creates a duplicate second Chord Lane.

### `NEG-2`: Track Roll `Lock` Blocks Non-Chord Clicks
- In Track Roll with `Lock` enabled and `[0, 4)` = `Em` (`E/G/B`): clicking `F4` (MIDI `65`) at beat `1.0` adds zero notes and displays a clear lock toast; clicking `G4` (MIDI `67`) adds the note normally.
