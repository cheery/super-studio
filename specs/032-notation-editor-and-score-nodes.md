# Spec 032: Notation Editor (Sheet Music View) & Multi-Stave Partituuri (`score`) Node (`WRK-038`)

**Status:** Verified (shipped)

> **Status:** Spec ready (`2026-12-22`).
> **Goal:** Add a pure-Python music-notation engraving engine (`core/notation.py`), a canonical multi-stave Partituuri (`score`) DAG node kind in `core/`, a `Piano | Steps | Score` view toggle inside the single-Phrase Editor, and a dedicated Gesso GPU Multi-Stave Partituuri Editor with vertical beat-aligned staves, live multi-instrument polyphonic preview, and 1-click **Score → Track** rendering.

---

## 1. Design Principles

1. **Single Canonical Musical Source of Truth (Zero Parallel Notation Format):**
   Every note drawn or edited in `Score` view (inside Phrase Editor OR on any editable staff of a `score` Partituuri node) reads and mutates the exact canonical `phrase.payload["notes"]`, `note["shells"]`, and `phrase.lyrics_text` / `lyrics_node_id` via existing `CommandBus` verbs (`note.add`, `note.move`, `note.resize`, `note.delete`, `note.toggle_shell`, `phrase.set_meter`, `phrase.set_bars`). Switching `Piano | Steps | Score` never converts or loses timing/velocity/shell data (`INV-3`).
2. **Pure Headless Engraving Engine (`core/notation.py`, `G06-core-boundary` clean):**
   All music theory & engraving layout logic — key signature accidentals (`-7..+7` fifths), enharmonic diatonic pitch spelling with bar-scoped active/courtesy accidentals (`♯`, `♭`, `♮`), inverse staff-step click-to-MIDI mapping, barline splitting with ties, standard rhythmic value decomposition (`whole`, `dotted_half`, `half`, `dotted_quarter`, `quarter`, `dotted_eighth`, `eighth`, `sixteenth`), automatic measure rests, chord stacking with 2nd-interval head offsets, stem direction, beat-grouped beaming, Grand Staff splitting, percussion staff mapping, Note Shell articulations, and syllable alignment — lives in pure stdlib `core/notation.py` (`< 1 ms` per phrase, 100% offline-testable).
3. **First-Class Multi-Stave Partituuri (`score`) DAG Node:**
   A `score` node stacks ordered staves, each binding `(phrase_id, voice_id, clef, label, channel, mute, solo)`:
   - **Shared-Phrase Multi-Instrument Routing:** Multiple staves MAY bind the **same `phrase_id`** to **different `voice_id`s** (e.g., doubling a melody across Violin + Flute, or chords across Piano + Strings). Editing that phrase updates every staff referencing it live, and Score→Track produces a distinct `(phrase_id, voice_id)` audio realization per staff!
   - **Live Procedural Staff Support:** Any staff may reference an immutable derived procedural `phrase` (`phrase.chords`, `phrase.arpeggiate`, `phrase.harmonize`, `phrase.transpose`, etc.); upstream edits & recomputes immediately reflect in the Partituuri, with an amber `ƒ` badge and 1-click `Thaw` on the staff header.
   - **Full DAG Provenance:** `extract_structural_refs("score", payload)` and `rewrite_structural_refs("score", ...)` include every staff's `phrase_id` and `voice_id`, giving `score` nodes automatic upstream/downstream lineage, cycle checks, `replace_node` rewriting, and pruning protection.
4. **Zero-Tofu Vector Engraving in Gesso (`ui/notation_draw.py`):**
   DejaVuSans supports `♯`, `♭`, `♮`, `♩`, `♪`, `♫`, `♬`, `≡` cleanly, while Unicode clefs (`𝄞`, `𝄢`) are missing from DejaVuSans. Therefore Treble, Bass, and Percussion clefs — as well as noteheads (filled/hollow/cross), stems, flags, sloped beams, curved ties, rests, braces, and ledger lines — are drawn as crisp GPU vector geometry (`polyline`, `polygon`, `rounded_rect`) in `ui/notation_draw.py`.

---

## 2. Canonical `score` Node Schema (`core/kinds.py`)

Registered in `default_kind_registry()` as kind `"score"`:

```json
{
  "name": "Full Score",
  "length_bars": "8",
  "time_sig": "4/4",
  "key": "",
  "staves": [
    {
      "staff_id": "staff_1",
      "label": "Soprano",
      "phrase_id": "phrase_0001",
      "voice_id": "voice_0001",
      "clef": "treble",
      "channel": "soprano",
      "mute": false,
      "solo": false
    }
  ]
}
```

### Normalization Rules
- `name`: non-empty string (default `"Score"`).
- `length_bars`: canonical positive Decimal string (default `"4"`).
- `time_sig`: optional canonical meter string via `canonical_time_sig`; omitted when `"4/4"` (matching `phrase` & `track` conventions).
- `key`: optional string (default `""`, meaning inherit `#project.key`); when non-empty, validated with `parse_key_signature()`.
- `staves`: list of dicts, each validated with:
  - `staff_id`: non-empty unique string (auto-filled `staff_1`, `staff_2`, … if missing).
  - `label`: string (may be empty — UI falls back to voice/phrase display name).
  - `phrase_id`: non-empty string (node ID of a `phrase` node).
  - `voice_id`: string (optional, `""` allowed when unbound).
  - `clef`: one of `("auto", "treble", "bass", "grand", "percussion")` (default `"auto"`).
  - `channel`: slug/string (optional, defaults to `""`).
  - `mute`: bool (default `False`).
  - `solo`: bool (default `False`).

---

## 3. Pure Notation Engraving Contract (`core/notation.py`)

### Key Functions & Data Structures
- `VALID_CLEFS = ("auto", "treble", "bass", "grand", "percussion")`
- `key_signature_info(key: str) -> KeySignatureInfo`:
  - Maps any key string (`C major`, `A minor`, `F# minor`, `Bb major`, `D dorian`, etc.) to `fifths` (`-7..+7`), `accidental_type` (`"sharp"|"flat"|"none"`), `key_accidentals: dict[int, int]`, and clef-specific `signature_steps(clef)`.
- `resolve_clef(clef: str, notes: Sequence[Mapping[str, Any]], *, voice_payload: Mapping[str, Any] | None = None) -> str`:
  - Resolves `"auto"` into `"percussion"` (drum kit / GM drum-range notes), `"bass"` (median pitch `< 55`), `"grand"` (pitch span `>= 18` crossing C4), or `"treble"`.
- `midi_to_diatonic(pitch: int, key_info: KeySignatureInfo, measure_state: dict[tuple[int, int], int]) -> tuple[int, str]`:
  - Returns `(diatonic_step, accidental_display)` where `accidental_display` is `""`, `"#"`, `"b"`, or `"n"` (natural), updating bar-scoped `measure_state`.
- `staff_step_to_midi(staff_step: int, clef: str, key_info: KeySignatureInfo) -> int`:
  - Inverse mapping for interactive clicks on a staff line/space (respecting key signature accidentals!).
- `engrave_phrase_to_measures(notes, *, length_bars, time_sig="4/4", key="C major", clef="auto", voice_payload=None, syllables=None) -> EngravedStaff`:
  - Splits barline-crossing or compound durations into tied standard rhythmic figures (`whole`, `half`, `quarter`, `eighth`, `sixteenth` + `dotted: bool`).
  - Groups simultaneous notes into `EngravedChord`s with `sub_staff` (`0` = primary/treble, `1` = bass in `"grand"`), `stem_dir` (`+1` up / `-1` down), `head_dx_offsets` for 2nd-interval clusters, `ledger_steps`, `articulations` (from Note Shells), and `syllable` alignment.
  - Emits beat-grouped `EngravedBeam`s for consecutive eighth/sixteenth chords and `EngravedRest`s filling empty rhythmic gaps in every measure.

---

## 4. Engine Score-to-Track Render (`engine/runner.py`)

### `StudioRunner.render_score_to_track(graph, score_id, *, seed=42, track_name="", engine_override=None) -> ScoreToTrackResult`
- Resolves `score` node (`score_id`). Rejects non-`score` nodes or empty active staves cleanly.
- Selects active staves: if any staff has `solo=True`, only soloed staves; else all staves with `mute=False`.
- For each active staff:
  - Looks up `phrase` (`staff["phrase_id"]`) and `voice` (`staff["voice_id"]`, or first project voice if empty).
  - Calls `self.render_realization(graph, phrase_id=..., voice_id=..., seed=seed, engine_id=engine_override)` — reusing existing content-addressed takes whenever `(phrase, voice, seed)` is unchanged (`cache_hit=True`)!
  - If two staves share the SAME `phrase_id` with DIFFERENT `voice_id`s, each produces its own distinct realization and lane!
- Builds (or updates if `track_id` passed) a canonical multi-lane `track` node (`length_bars` matching score, `time_sig` matching score) with one lane and one clip at `start_beat=0` per active staff, routed to `staff["channel"]` (or slug of staff label / voice name).
- Returns `ScoreToTrackResult(track_node, realization_ids, rendered_count, reused_count, warnings)`.

---

## 5. CommandBus Verbs (`ui/commands.py`)

All verbs persist atomically via `StudioApp` with full Undo/Redo and `.ss` transcript logging:
- `score.create [name="Full Score"] [bars=4] [time_sig=4/4] [key=""] [phrase=<pid>] [voice=<vid>] [clef=auto]`
- `score.add_staff <score_id> phrase=<pid> [voice=<vid>] [clef=auto] [label=""] [channel=""]`
- `score.update_staff <score_id> <staff_id> [phrase=<pid>] [voice=<vid>] [clef=...] [label=...] [channel=...] [mute=true|false] [solo=true|false]`
- `score.move_staff <score_id> <staff_id> delta=<-1|1>`
- `score.remove_staff <score_id> <staff_id>`
- `score.set_bars <score_id> <bars>`
- `score.set_meter <score_id> <time_sig>`
- `score.set_key <score_id> <key>`
- `score.to_track <score_id> [seed=42] [engine=...] [name=...]`

---

## 6. Gesso Studio UI (`ui/notation_draw.py` & `ui/gesso_app.py`)

1. **Phrase Editor `Piano | Steps | Score` Toggle:**
   - Adds `"score"` tab to `"phrase_view_tabs"`.
   - Toolbar adds Clef selector (`Auto/Treble/Bass/Grand/Perc`), Duration selector (`1/1`, `1/2`, `1/4`, `1/8`, `1/16`), Dotted toggle (`·`), bar length (`−b`/`+b`), and horizontal zoom (`−`/`+`).
   - Clicking empty staff inserts canonical note via `note.add` with instant audition; clicking notehead selects (syncing Note Shells dock); dragging notehead moves pitch/beat via `note.move`; right-clicking notehead deletes via `note.delete`.
   - Live `Space` playback sweeps a vertical cyan playhead across the engraved measures.
2. **Revolver Chamber + Outliner + Dedicated Multi-Stave Partituuri (`score`) Editor:**
   - Adds `♬ Score` chamber to the Revolver Bar (`revolver:score`) and `SCORES` group in Left DAG Outliner Rail (`+ Score` available from Canvas/Outliner/Score toolbar).
   - Multi-stave vertically beat-aligned view with Left Staff Rail (`188 px`: label, `ƒ` badge if derived, voice name, clef badge, `M`/`S`, `↑`/`↓`, `×`) and Selected Staff Inspector (`Phrase`, `Voice`, `Clef`, `Label`, `+ Add Staff`, `Thaw`).
   - Shared beat axis across all staves with connected vertical system barlines, horizontal & vertical scroll, direct note editing on any editable staff (live reflection across duplicate-phrase staves!), and read-only guard on derived procedural staves.
   - **Live Multi-Instrument Polyphonic Score Preview (`play_mode == "score"`):** Renders/mixes all active staves (using each staff's WASM cartridge when `engine_id == "wasm_synth"`, otherwise shell-aware guide synth) into multi-channel `LiveAudioEngine` scenes with subtle stereo spread and a single synchronized vertical cyan playhead across all staves.
   - **1-Click `✦ → Track`:** Runs `score.to_track` (non-blocking or instant for fast engines) and focuses the resulting multi-lane `track` node.

---

## 7. Worked Examples (POS & NEG)

### Example 1 (POS): Key Signature, Barline Tie & Multi-Instrument Shared Phrase
- Key is `D major` (`+2` sharps: `F#`, `C#`), meter `4/4`.
- Phrase `p_mel` has two notes: `F#4 (MIDI 66)` at beat `0.0` dur `1.0`, `F4 (MIDI 65)` at beat `1.0` dur `1.0`, and `A4 (MIDI 69)` at beat `3.5` dur `1.5` (crossing barline into bar 2!).
- `engrave_phrase_to_measures(...)` produces:
  - Bar 1: `F#4` with `accidental=""` (in key of D major!), `F4` with `accidental="n"` (natural sign!), rest beat `2.0..3.5`, `A4` eighth at `3.5` with `tie_to_next=True`.
  - Bar 2: `A4` quarter at `4.0` with `tie_from_prev=True`, followed by rests filling beats `5.0..8.0`.
- Score `sc_duo` binds TWO staves to the **same** `p_mel`: `staff_1` (`voice_violin`, `treble`) and `staff_2` (`voice_flute`, `treble`).
- Calling `note.add p_mel pitch=74 beat=2 dur=1` updates `p_mel` once; both staves in `sc_duo` immediately display `D5`, and `score.to_track sc_duo engine=guide_synth` produces a 2-lane Track with **two distinct realizations** (`(p_mel, voice_violin)` and `(p_mel, voice_flute)`).

### Example 2 (NEG): Invalid Clef, Missing Staff Phrase & Editing a Derived Staff
- Creating a `score` with `clef="soprano_invalid"` raises `PayloadValidationError`.
- Creating a `score` with empty `phrase_id=""` raises `PayloadValidationError`.
- Clicking to add a note on a `score` staff bound to an immutable derived phrase (`phrase.arpeggiate`) rejects mutation cleanly (`ImmutableNodeError`) without modifying the graph; user clicks `Thaw` to edit an independent copy.

---

## 8. Verification Plan

1. `tests/test_notation_and_score.py`:
   - Pure `core/notation.py` unit tests: key signatures (`C`, `D`, `F`, `Eb`, `F#m`, `C#`), bar-scoped accidentals & naturals, inverse click `staff_step_to_midi`, barline tie splitting, rest generation, beaming groups, Grand Staff split, Percussion staff mapping, Note Shell articulations, and Finnish syllable alignment.
   - Canonical `score` DAG tests: normalization, POS/NEG validation, `extract_structural_refs` & `rewrite_structural_refs` (including `replace_node` & `rename_node` propagation), shared-phrase multi-instrument routing, `score.*` `CommandBus` verbs, Undo/Redo, and `score.to_track` idempotent multi-lane Track creation.
   - Gesso `HeadlessSession` UI tests: Phrase Editor `Piano | Steps | Score` editing (add/select/delete canonical notes on staff + live playhead overlay), Multi-Stave Partituuri Editor (add staff, shared-phrase live sync, procedural derived staff `ƒ` display, live polyphonic `play_mode == "score"` audio output > 0 RMS, 1-click `✦ → Track`), rendering golden PNGs (`phrase_score_view.png`, `partituuri_multi_stave.png`) for visual inspection.
2. Full `pytest -q tests` + `tools/gate.py` (`7/7` + `--self-test`).
