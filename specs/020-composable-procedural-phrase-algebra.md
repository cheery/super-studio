# SPEC-020 — Composable Procedural Phrase Algebra (`WRK-016`)

- **Work item:** `WRK-016`
- **Status:** Verified (shipped)
- **Depends on:** `specs/001-provenance-dag.md`, `specs/015-command-oriented-canvas-dag-ui.md`, `specs/016-revolver-selection-and-kind-editors.md`, `specs/018-studio-ergonomics-phrase-track-mixer.md`

## Problem & Scope

Hand-drawing repetitive chord voicings, arpeggios, basslines, and rhythmic grooves in the Piano Roll is tedious, yet monolithic one-off "MIDI generator plugins" fight Super Studio's Provenance-First DAG and trap musicians inside opaque presets.

Instead, every procedural tool is modeled as a pure, composable **DAG `Derivation` over canonical `phrase` (plus `decimal`/`text`) nodes**. Sources produce ordinary `phrase` nodes, combinators transform or combine *any* `phrase` nodes (procedural or hand-drawn in the Piano Roll), and `phrase.merge` / `phrase.concat` compose multiple procedural and handmade parts into **one single canonical `phrase` object** ready for polyphonic rendering (e.g., Stem Synth Piano or Strings), live audition, or 1-click `Thaw` into manual note editing.

### Architecture & Module Boundaries

1. **Pure Headless Music-Theory & Combinator Core (`core/procedural.py`)** — strictly zero third-party / `ui` / `engine` / `torch` imports (`G06-core-boundary` clean):
   - **Key & Chord Engine**:
     - `parse_key_signature(key: str) -> tuple[int, str]` supporting major, minor, dorian, mixolydian, lydian, phrygian (`"C# major"`, `"A minor"`, `"Dm"`, `"F#m"`, `"Bb dorian"`).
     - `parse_chord_symbol(token: str, *, key: str = "C major", octave: int = 3, voicing: str = "close") -> list[int]` supporting letter chords (`C`, `Am`, `Fmaj7`, `G7`, `Dm7`, `Bdim`, `Bm7b5`, `Csus2`, `Dsus4`, `Aadd9`, `E5`, slash bass `C/E`), Roman numerals resolved against `key` (`I`, `ii`, `iii`, `IV`, `V`, `vi`, `vii°`, `i`, `VI`, `III`, `VII`, `V7`, `bVII`), rests (`_`, `.`, `NC`, `N.C.`), and voicings (`close`, `open`, `drop2`, `shell`, `power`, `spread`).
     - `parse_progression(progression: str, total_bars: float) -> list[tuple[float, float, str]]` parsing pipe-separated bars (`"Am | F | C | G"`, multi-chord bars `"Am F | C G"`), tiling cleanly across `total_bars`.
   - **Generators (Sources → canonical `phrase` payload)**:
     - `generate_chord_phrase(progression, *, key="C major", bars=4.0, octave=3, voicing="close", velocity=84, gate=0.95, name="")`
     - `bjorklund_pattern(k: int, n: int, rotation: int = 0) -> list[int]`
     - `generate_euclidean_phrase(k, n, *, rotation=0, step_beats=0.25, bars=4.0, pitch=60, velocity=96, accent_velocity=116, accent_every=4, swing=0.0, gate=0.8, name="")`
   - **Combinators (`phrase` [+ `phrase`] → canonical `phrase` payload)**:
     - `arpeggiate_phrase(src, *, pattern="up", rate_beats=0.25, octaves=1, gate=0.85, seed=42, name="")` (`pattern`: `up`, `down`, `updown`, `downup`, `chord`, `random`).
     - `apply_rhythm_to_phrase(harmony, rhythm, *, mode="chord", octaves=1, gate=0.9, seed=42, name="")` (`mode`: `chord`, `arp_up`, `arp_down`, `arp_updown`, `bass`, `bass_oct`). Wraps the shorter phrase modulo its `length_bars` so a 1-bar Euclidean rhythm drives a 4-bar chord progression seamlessly.
     - `merge_phrases(payloads, *, bars=None, dedupe=True, name="")` — composes 2+ phrases into **one single `phrase`**, keeping higher velocity on exact `(start_beat, pitch)` collisions when `dedupe=True`, sorting by `(start_beat, pitch)`, and preserving lyrics if present.
     - `concat_phrases(payloads, *, name="")` — appends 2+ phrases sequentially with cumulative beat offsets and summed `length_bars`.
     - `harmonize_phrase(src, *, degree=3, key="C major", include_source=False, velocity_scale=0.88, name="")` — diatonic scale-step harmonization locked to `key`; when `include_source=True`, merges original + harmony into one single `phrase`.
     - `humanize_phrase(src, *, timing_beats=0.02, vel_jitter=10, seed=42, name="")` — deterministic seeded micro-timing & velocity variation clamped within `[0, length_bars*4]` and `[1, 127]`.
     - `repeat_phrase(src, *, times=2, name="")` — repeats a phrase `times` (`2..16`) sequentially.

2. **Live DAG Derivations & Topological Recompute (`engine/runner.py`, `ui/controller.py`)**:
   - Wire all 9 procedural commands into `StudioRunner` (`derive_phrase_chords`, `derive_phrase_euclidean`, `derive_phrase_arpeggiate`, `derive_phrase_apply_rhythm`, `derive_phrase_merge`, `derive_phrase_concat`, `derive_phrase_harmonize`, `derive_phrase_humanize`, `derive_phrase_repeat`) and register matching handlers in `StudioRunner._recompute_single_stale`.
   - `phrase.chords` wires a real upstream `text` node (`progression`) + `#project.key` (if bound) so editing the chord text or `#project.key` cascades staleness through the entire downstream chain!
   - `phrase.euclidean` wires real upstream `decimal` nodes (`k`, `n`, `rot`) so editing `k` cascades staleness through downstream `apply_rhythm` / `merge` nodes!
   - `phrase.merge` and `phrase.concat` store multi-input tuples `inputs={"phrases": (id1, id2, ...)}` natively in `Derivation.inputs`.
   - Every derived procedural phrase supports 1-click `Thaw` into a manually editable copy (preserving `ThawOrigin`) and full Undo/Redo.

3. **Command Bus (`ui/commands.py`) & Gesso Studio UI (`ui/gesso_app.py`)**:
   - Typed 1-line commands (all logged to `.ss` transcript & Undo/Redo):
     - `phrase.chords <progression> [bars=4] [voicing=close] [octave=3] [name=...]`
     - `phrase.euclidean <k> <n> [rot=0] [step=0.25] [bars=4] [pitch=60] [swing=0] [name=...]`
     - `phrase.arpeggiate <phrase_id> [pattern=up] [rate=0.25] [octaves=1] [gate=0.85] [replace_id=...]`
     - `phrase.apply_rhythm <harmony_id> <rhythm_id> [mode=chord] [octaves=1] [gate=0.9]`
     - `phrase.merge <id1> <id2> [id3 ...] [name=...]`
     - `phrase.concat <id1> <id2> [id3 ...] [name=...]`
     - `phrase.harmonize <phrase_id> [degree=3] [include_source=true] [replace_id=...]`
     - `phrase.humanize <phrase_id> [timing=0.02] [vel=10] [seed=42] [replace_id=...]`
     - `phrase.repeat <phrase_id> [times=2] [replace_id=...]`
   - **Gesso Phrase Editor `+ Compose` Modal** (native Gesso `z_layer=10` / `layer=10` modal popover):
     - **Sources**: Chord Progression input (`Am | F | C | G` / `i | VI | III | VII`) + Voicing dropdown + `✦ Chords`; Euclidean `k`, `n`, `rot` inputs + `✦ Rhythm`.
     - **Compose into Phrase**: Target second-phrase picker + `Arpeggiate`, `Apply Rhythm`, `Merge into 1 Phrase`, `Concat`, `Harmonize (+3rd)`, `Humanize`, and `Repeat ×2` actions!
   - **Phrase Right-Click `NodeContextMenu`**: adds quick `Arpeggiate (Up)`, `Harmonize (+3rd Layer)`, and `Repeat ×2` entries.

## Invariants & Worked Examples

1. **POS Example 1 — Multi-Stage Composable Pipeline into One Phrase:**
   - Generate `chords = phrase.chords("i | VI | III | VII", bars=4)` in `A minor` (`#project.key`).
   - Generate `rhythm = phrase.euclidean(5, 8, step=0.5, bars=1)` (`E(5,8)` Cuban cinquillo `[1,0,1,1,0,1,1,0]`).
   - Derive `comp = phrase.apply_rhythm(chords, rhythm, mode="chord")` (4-bar harmony gated by 1-bar tiled rhythm = 20 rhythmic chord strikes).
   - Derive `bass = phrase.apply_rhythm(chords, rhythm, mode="bass_oct")` (root bassline locked to the exact same groove).
   - Compose `piano = phrase.merge(bass, comp)` → **ONE single `phrase` node** containing both left-hand bass and right-hand rhythmic chords, sorted and deduplicated!
2. **POS Example 2 — Live Upstream Parameter Reactivity + Topological Recompute:**
   - Update `chords`'s upstream progression `text` node from `"i | VI | III | VII"` to `"i | iv | V7 | i"` (or update `rhythm`'s `k` `decimal` node from `5` to `3`).
   - Assert `chords`, `comp`, `bass`, AND `piano` are all transitively marked `stale`.
   - Call `recompute_all_stale()` → all nodes refresh in exact topological order (`chords -> comp/bass -> piano`), updating `piano`'s pitches/onsets automatically.
3. **POS Example 3 — Handmade + Procedural Composition + Thaw:**
   - Merge a hand-edited melody `phrase_piano` with a derived `phrase.harmonize(phrase_piano, degree=3, include_source=False)` or `comp` via `phrase.merge`, verify notes combine cleanly into one `phrase`, then `Thaw` the merged phrase and edit a single note manually without mutating any upstream generator!
4. **NEG Example 4 — Validation & Boundary Guards:**
   - `bjorklund_pattern(k=9, n=8)` raises `ValueError` (`0 <= k <= n`, `n >= 1`).
   - `parse_chord_symbol("Z#99bogus")` raises `ValueError`.
   - `phrase.merge` with fewer than 2 phrases raises `ValueError`.
   - `core/procedural.py` imports zero forbidden modules (`G06-core-boundary` passes).

## Blind Spots

- `parse_chord_symbol` covers standard pop/folk/jazz triads, 7ths, sus2/sus4, add9, power chords, slash basses, and diatonic Roman numerals; exotic altered upper extensions (e.g. `C13#11b9`) fall back to validation error rather than guessing.
- `arpeggiate_phrase` and `apply_rhythm_to_phrase` sample active notes at discrete beat points; overlapping legato melodies that are not block chords will reflect whichever notes sound at each sample instant.
