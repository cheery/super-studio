# SPEC-026: Composable Stackable Note Shells ("Nuottikuoret") & Lead-In/Tail-Out Note Slides (`WRK-032`)

**Status:** Verified (shipped)

> **Status:** Active (`WRK-032`)
> **Seams:** `core/{shells,kinds,__init__}.py` ↔ `engine/{protocol,guide_synth,gesture_schema,wasm_synth_engine,svs_planner,stem_planner}.py` ↔ `ui/{commands,gesso_app}.py`

## 1. Purpose

Musicians composing expressive lines (e.g., gothic violins, baritone vocals, solo leads) need per-note pitch slides (both **lead-in** scoop/glide and **tail-out** fall/glide) plus other expressive note modifiers (`vibrato`, `tremolo`, `volume`, `swell`, `accent`, `staccato`) **without cluttering ordinary Piano Roll notes with accidental drag handles**.

Modeling articulations as **composable, stackable Note Shells ("kuoret")** solves both problems at once:
1. Plain notes stay 100% clean (zero slide handles to bump into during normal move/resize edits).
2. Dressing a note with `slide` reveals dedicated draggable lead-in and tail-out slide handles & pitch-glide curves on that note only.
3. Shells from distinct functional groups **stack** cleanly (e.g. `slide + vibrato + swell + volume`), while shells within the same exclusive group (e.g. `swell` ↔ `accent` ↔ `staccato`) cleanly replace each other.

---

## 2. Canonical Schema & Stacking Rules (`SH-1`)

Each note in `phrase.payload["notes"]` may optionally include `"shells": list[dict]`.
When empty, `"shells"` is **omitted** from the normalized note dict so all existing phrases preserve bit-identical content hashes.

### Shell Registry (`NOTE_SHELL_SPECS` in `core/shells.py`)

| `type` | `group` | Stacks with | Badge | Default parameters & bounds |
|---|---|---|---|---|
| `slide` | `pitch` | `vibrato`, `mod`, `level`, `dynamics` | `↗` | `in_st: -2.0` `[-24, +24]`, `in_beats: 0.25` `[0.0, 8.0]`, `out_st: 0.0` `[-24, +24]`, `out_beats: 0.25` `[0.0, 8.0]`, `curve: "smooth"` (`smooth` \| `linear` \| `exp`) |
| `vibrato` | `vibrato` | `pitch`, `mod`, `level`, `dynamics` | `∿` | `depth_cents: 38.0` `[5, 150]`, `rate_hz: 5.8` `[2.0, 12.0]`, `delay_frac: 0.2` `[0.0, 0.7]` |
| `tremolo` | `mod` | `pitch`, `vibrato`, `level`, `dynamics` | `≡` | `rate_hz: 10.0` `[3.0, 20.0]`, `depth: 0.55` `[0.05, 0.95]` |
| `volume` | `level` | `pitch`, `vibrato`, `mod`, `dynamics` | `♪` | `gain_db: 3.0` `[-18.0, +12.0]` |
| `swell` | `dynamics` | `pitch`, `vibrato`, `mod`, `level` | `◊` | `peak_pos: 0.65` `[0.15, 0.9]`, `min_gain: 0.25` `[0.05, 0.9]` |
| `accent` | `dynamics` | `pitch`, `vibrato`, `mod`, `level` | `>` | `boost: 1.35` `[1.05, 1.8]`, `decay_frac: 0.35` `[0.1, 0.8]` |
| `staccato` | `dynamics` | `pitch`, `vibrato`, `mod`, `level` | `·` | `gate: 0.45` `[0.15, 0.85]` |

### Invariants
- **Canonical ordering:** Normalized `shells` are ordered deterministically by group order `("pitch", "vibrato", "mod", "level", "dynamics")`.
- **Single shell per group:** A single note cannot contain two shells of the same `group` (e.g. `swell` and `staccato` simultaneously raises `PayloadValidationError` on raw validation; `apply_note_shell()` automatically replaces the existing shell in that group).
- **Backward compatibility:** Notes without `"shells"` (or with `"shells": []`) normalize without the `"shells"` key.

---

## 3. Pure-Python Note Shell Evaluator (`SH-2`)

In `core/shells.py` (stdlib-only, zero `numpy`/`torch`/`ui` imports):
- `effective_note_duration(shells, note_dur_sec) -> float`: applies `staccato.gate` (clamped `>= 0.025 s`).
- `slide_pitch_offset_st(slide_shell, t_local, note_dur, sec_per_beat) -> float`:
  - Computes smooth/linear/exp pitch offset (in semitones) during `[0, eff_in_sec]` (from `in_st` → `0`) and `[note_dur - eff_out_sec, note_dur]` (from `0` → `out_st`).
  - When `in_sec + out_sec > note_dur`, proportionally scales both windows so they meet seamlessly without discontinuity.
- `evaluate_note_shells(shells, t_local, note_dur, *, sec_per_beat=0.5) -> tuple[float, float, float, float]`:
  Returns `(pitch_offset_st, amp_mult, brightness_mult, onset_boost)` at `t_local ∈ [0, eff_dur]`.

---

## 4. Engine Integration (`SH-3`)

1. **Protocol (`engine/protocol.py`):** `GuideNote` gains optional `shells: tuple[dict[str, Any], ...] = ()` populated by `phrase_notes_to_guide_notes()`.
2. **Gestate WASM (`engine/wasm_synth_engine.py`):**
   - `apply_shells_to_gesture_stream(stream, notes, bpm=...)` overlays `slide` directly onto `stream.nominal_midi` (allowing full `±24 st` slides unconstrained by `±200c` `pitch_dev`), overlays `vibrato` onto `pitch_dev_cents`, and modulates `amplitude`, `brightness`, `onset_impulse`, and `voicing` for `volume`, `swell`, `accent`, `staccato`, and `tremolo`.
3. **SVS 2.0 (`engine/svs_planner.py`):**
   - `_ScoreNote` preserves `shells`; `plan_phrase_frames()` applies `slide` + `vibrato` onto `f0_hz` (in semitones) and `volume`/`swell`/`accent`/`staccato`/`tremolo` onto `energy` & active window.
4. **Guide Synth (`engine/guide_synth.py`) & Live Piano Roll Preview (`ui/gesso_app.py`):**
   - `render_notes_to_guide()` integrates instantaneous frequency `phase = 2π ∑ f(t)/sr` for notes wearing `slide`/`vibrato` and applies `amp_mult(t)` for `volume`/`swell`/`accent`/`staccato`/`tremolo`.
   - `_sync_audio_for_melody()` uses `render_notes_to_guide()` published to `LiveAudioEngine` whenever the active phrase contains any shelled note, so pressing `Space` in Piano Roll immediately auditions exact slides and shells!
5. **Stem Synth v1 (`engine/stem_planner.py` + `engine/stem_engine.py`):**
   - `stem_planner.py` honors `staccato` (shortens active frames by `gate`), `volume` (scales `vel`), `accent` (boosts velocity + stronger onset impulse), and `swell` (shapes `active_vel[t, key]` over the note's span).
   - `stem_engine.py` forwards `shells` in `job["notes"]` and applies `apply_note_shells_to_audio()` (time-preserving phase-vocoder pitch-contour warping + smooth `tremolo`) for notes wearing `slide`, `vibrato`, or `tremolo`, automatically splitting overlapping polyphonic chords into separate plain + sliding passes so even a single note inside a chord slides cleanly!
   - *(Future `WRK-007-full` Stem Synth v2 will replace the post-render pitch DSP with native polyphonic per-key `pitch_frac ∈ [-0.5, +0.5]` / continuous `f0_hz` conditioning.)*

---

## 5. CommandBus Verbs (`SH-4`) & Piano Roll UI (`SH-5`)

### Typed Commands (`ui/commands.py`)
- `note.set_shell <phrase_id> idx=<i[,j...]> type=<shell_type> [param=val ...]`
- `note.toggle_shell <phrase_id> idx=<i[,j...]> type=<shell_type> [param=val ...]`
- `note.remove_shell <phrase_id> idx=<i[,j...]> type=<shell_type>`
- `note.clear_shells <phrase_id> idx=<i[,j...]>`
- `note.set_slide <phrase_id> idx=<i[,j...]> [in_st=...] [in_beats=...] [out_st=...] [out_beats=...] [curve=...]`

All commands mutate canonical `phrase.payload["notes"]` with full Undo/Redo and replayable `.ss` transcripts.

### Piano Roll UI (`ui/gesso_app.py`)
- **Note Shell Strip** (shown when 1+ notes are selected in Phrase Editor):
  - 1-click shell toggle pills (`↗ Slide`, `∿ Vib`, `≡ Trem`, `♪ Vol`, `◊ Swell`, `> Acc`, `· Stac`, `× Clear`) working on single or multi-selected notes.
  - Inline parameter steppers for active shells on the focused selected note (`In ±st`, `In len`, `Out ±st`, `Out len`, `Vol ±dB`, `Vib depth`, etc.).
- **Zero-Collision Slide Handles:**
  - Plain notes render cleanly with zero slide handles.
  - Notes wearing shells display compact badge symbols (`↗ ∿ ≡ ♪ ◊ > ·`).
  - Notes wearing `slide` render diagonal lead-in & tail-out glide lines and two small diamond handles (`slide_in` on left, `slide_out` on right). Dragging a handle vertically adjusts `in_st`/`out_st` (0.5 st resolution) and horizontally adjusts `in_beats`/`out_beats`.

---

## 6. Worked Examples (Verification Contract)

- **POS-01 (Stacking & Exclusivity):** Applying `slide`, `vibrato`, `volume`, and `swell` to a note stacks all 4 shells in deterministic order; then applying `accent` replaces `swell` (same `dynamics` group) while preserving `slide`, `vibrato`, and `volume`. Removing all shells omits `"shells"` and restores the exact original content hash.
- **POS-02 (Engine Pitch & Dynamics):** A 1-second `A4` (`69`) note wearing `slide(in_st=-5, in_beats=0.5, out_st=+3, out_beats=0.5)` + `volume(gain_db=+4)` produces rising initial F0 (`E4 → A4`) and rising tail F0 (`A4 → C5`) across `guide_synth`, `wasm_synth` (`GestureStream.nominal_midi`), and `svs_planner` (`SVSFrameFeatures.f0_hz`), and higher RMS than a dry note.
- **POS-03 (UI Zero-Collision & Slide Handle Drag):** In `HeadlessSession`, clicking/dragging a plain note moves it normally with zero slide handles; executing `note.toggle_shell ... type=slide` reveals the `slide_in` / `slide_out` handles, and dragging the right `slide_out` handle downward updates `out_st < 0` in canonical `phrase` state with full Undo/Redo.
- **NEG-01 (Invalid Shell / Duplicate Group Rejected):** Creating a `phrase` with an unknown shell type (`type="laser"`) or two shells from the same group (`[swell, staccato]`) raises `PayloadValidationError`.
