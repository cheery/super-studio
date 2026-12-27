# SPEC-081: Functional Harmony Chord Generator (`core/harmony.py`) & Piano Roll Harmonic Tone-Role Distinction (`WRK-083`)

> Status: **Accepted** · Card: `WRK-083` · Owner: Core + Procedural Lab + Phrase Piano Roll

## 1. Problem & Motivation

Super Studio already provides basic text-to-block-chord generation (`core/procedural.py::generate_chord_phrase`, `phrase.chords`), 7 modes in `SCALE_INTERVALS`, and a binary `Mask` highlight in the Piano Roll (chord tone vs. non-chord tone). However:

1. **No harmonic intelligence:** `phrase.chords` turns tokens into root-position block chords without knowing harmonic functions (`Tonic`, `Subdominant`, `Dominant`, `Modal Color`, `Borrowed`), tension curves, or section roles (`Verse`, `Pre-Chorus`, `Chorus`, `Bridge`, `Floating/No-I`, `Drone`).
2. **No Melody → Chords direction:** Musicians who compose melody-first (hand-drawn, MIDI-played, or hummed via `audio.to_phrase`) have no Viterbi functional harmonizer to propose chords underneath an existing melody.
3. **No pin-locked inpainting or 1-click reharmonization:** Users cannot lock anchor chords (e.g. bar 1 `vi`, bar 4 `V`), fill the gaps functionally, or click a bar to swap functional/modal/borrowed/extension substitutes with an explicit *"Why this chord?"* explanation.
4. **Parallel jumping block voicings & hardcoded 4/4 bars:** `generate_chord_phrase()` voices every chord independently without smooth voice-leading (`voicing="smooth"`), and `parse_progression()` assumes `4.0` beats/bar regardless of `time_sig`.
5. **Flat binary Piano Roll Mask:** Piano Roll `Mask` shading treats every non-chord pitch identically as purple "outside", hiding the crucial musical distinction between **Root**, **Chord Tone**, **Modal Characteristic Color Tone** (e.g. Dorian `6`, Lydian `#4`, Phrygian `b2`, Mixolydian `b7`), **In-Scale Tension** (`9`/`11`/`13`), and **Chromatic Outside** tones.

## 2. Architecture & Invariants

- **Pure stdlib core (`G06` clean):** All functional harmony tables, mode-aware transition weights, Viterbi melody harmonizer, pin-locked inpainting, substitute ranker, `"Why?"` explanation builder, and Piano Roll pitch-role classifier live in `core/harmony.py` (zero UI/engine/torch/numpy imports).
- **100% Provenance-compatible (`v1` zero hash drift):**
  - Generated chord phrases remain standard canonical `phrase.chords` derived nodes linked to `#project.key` and a `text` (`role="chord_progression"`) node — zero new node kinds and zero changes to existing `v1` golden fixtures.
  - Optional `time_sig` on `parse_progression()` / `generate_chord_phrase()` defaults to `"4/4"` (omitted in `params` when `"4/4"`).
  - `voicing="smooth"` is added to `VALID_VOICINGS` alongside existing `"close"`, `"open"`, `"drop2"`, `"shell"`, `"power"`, `"spread"`.
- **Fail-closed CommandBus & 1-step Undo:** Every new `harmony.*` verb validates arguments strictly, produces deterministic results for a given `seed`, and records canonical transcript commands.
- **Line-budget hygiene (`L02 <= 2000 L`):** The upgraded `♫ Chd` visual card inspector and Piano Roll tone-role drawing helper live in a dedicated mixin `ui/gesso/harmony_lab.py` (`GessoHarmonyLabMixin`) so `lab.py`, `phrase_score.py`, and `gesso_app.py` remain strictly `<= 2000 L`.

## 3. Core API Contract (`core/harmony.py`)

### 3.1 Harmonic Functions & Modal Colors
Five canonical function classes:
- `tonic` — Home / rest (`I`, `vi`, `iii` in major; `i`, `III`, `VI` in minor/modal).
- `subdominant` — Travel / departure (`IV`, `ii` in major; `iv`, `ii°` in minor).
- `dominant` — Tension / pull home (`V`, `V7`, `vii°` in major/minor).
- `modal_color` — Signature modal color chord highlighting the mode's characteristic degree:
  - Dorian: `IV`, `IV7`, `ii` (contains natural `6`)
  - Lydian: `II`, `II7`, `vii` (contains `#4`)
  - Phrygian: `bII`, `bIImaj7`, `bvii` (contains `b2`)
  - Mixolydian: `bVII`, `v` (contains `b7`)
  - Locrian: `bII`, `bv` (contains `b2`/`b5`)
- `borrowed` — Modal interchange / secondary color (`iv`, `bVI`, `bVII`, `bIII`, `II7`, `V7` in natural minor, `V/vi`, `V/V`).

Characteristic color intervals (semitones from mode root):
- `major`: `()` (standard diatonic reference)
- `minor`: `()` (standard natural minor reference)
- `dorian`: `(9,)` (major 6th)
- `lydian`: `(6,)` (augmented 4th / `#4`)
- `phrygian`: `(1,)` (minor 2nd / `b2`)
- `mixolydian`: `(10,)` (minor 7th / `b7`)
- `locrian`: `(1, 6)` (`b2` and `b5`)

### 3.2 Unified Four Workflows
1. `analyze_progression(progression, *, key="C major") -> list[ChordSlotAnalysis]`:
   - Parses bar/slot tokens (`Am | F | C | G` or `I | V | vi | IV`), classifies each slot's `function`, `tension` (`0.0..1.0`), `sounding_name`, `root_pc`, `chord_pcs`, `tension_pcs`, `explanation` (human-readable `"Why?"`), and `is_borrowed`.
2. `generate_section_progression(*, key="C major", section="verse", bars=4, spice=0.35, chords_per_bar=1, seed=42) -> HarmonyResult`:
   - Sections: `verse`, `pre_chorus`, `chorus`, `bridge`, `floating` (forbids `I`/`i` tonic), `drone` (pedal-point friendly color chords).
   - `bars` in `[1..16]` (fully supports odd lengths like `3`, `5`, `7`).
   - `spice` in `[0.0..1.0]`: `0.0` pure diatonic triads, `0.35` tasteful 7ths/occasional color, `0.7+` modal interchange & rich extensions.
3. `harmonize_melody_viterbi(melody_payload, *, key="C major", section="auto", spice=0.35, chords_per_bar=1, seed=42) -> HarmonyResult`:
   - Extracts beat-weighted & strong-beat-boosted pitch-class histograms per chord slot (honoring `time_sig`).
   - Scores candidate chords (diatonic + modal color + borrowed scaled by `spice`): rewards chord-tone hits on strong beats, rewards tasteful scale tensions (`9`/`11`/`13`) on weak/passing beats, penalizes `b9`/clashing non-scale notes.
   - Solves exact Viterbi DP over functional transition probabilities + section start/end priors.
4. `inpaint_progression(progression, *, key="C major", pinned_indices=(), section="auto", spice=0.35, seed=42) -> HarmonyResult`:
   - Keeps every slot in `pinned_indices` (and any non-wildcard slot if `pinned_indices` is empty and `?`/`_` wildcards exist) fixed, and solves the optimal functional path bridging all unpinned slots via Viterbi DP.
5. `suggest_substitutes(progression, slot_index, *, key="C major", melody_payload=None, spice=0.5, limit=8) -> list[ChordSubstitute]`:
   - Returns deduplicated, ranked substitutes across `functional`, `modal_color`, `borrowed`, and `extension` categories, each with `token`, `sounding_name`, `category`, `function`, `explanation`, and optional `melody_fit` (`0..1`).

### 3.3 Smooth Voice Leading (`voicing="smooth"`)
- In `core/procedural.py::generate_chord_phrase(..., voicing="smooth", time_sig="4/4")`:
  - First chord is voiced cleanly around `octave`.
  - Each subsequent chord evaluates all pitch-class inversions/octave placements within a comfortable span (`[base_low - 5, base_high + 7]`) and selects the voicing minimizing total voice-leading L1 semitone motion while keeping common tones stationary (and placing any explicit `/Bass` cleanly below).

### 3.4 Piano Roll Harmonic Tone-Role Classifier
- `classify_pitch_tone_role(pitch, *, key="C major", chord_pcs=None, chord_root_pc=None) -> str`:
  - Returns one of: `"root"`, `"chord_tone"`, `"modal_color"`, `"tension"`, `"scale"`, `"outside"`.
  - Priority when a Mask chord (`chord_pcs`) is active at beat `b`:
    1. `pc == chord_root_pc` -> `"root"`
    2. `pc in chord_pcs` -> `"chord_tone"`
    3. `pc in modal_characteristic_pcs(key)` (and in scale) -> `"modal_color"`
    4. `pc in scale_pcs` -> `"tension"` (9th / 11th / 13th melodic tension over the chord!)
    5. otherwise -> `"outside"` (chromatic passing/blue note)
  - Priority when no Mask chord is active (`chord_pcs is None`):
    1. `pc == key_root_pc` -> `"root"`
    2. `pc in modal_characteristic_pcs(key)` -> `"modal_color"`
    3. `pc in scale_pcs` -> `"scale"`
    4. otherwise -> `"outside"`

## 4. Worked Examples (`POS` / `NEG`)

- **POS-01 (Melody → Chords Viterbi):** A 4-bar C major melody emphasizing `E5` (bar 1), `A4` (bar 2), `F4` (bar 3), `D5–B4` (bar 4) harmonized with `harmonize_melody_viterbi(..., key="C major", section="chorus")` returns a 4-bar Roman progression starting on a `tonic` chord containing `E` (e.g. `I`), passing through `vi`/`IV`, and landing on a `dominant` (`V`/`V7`) or `tonic` cadence with high chord-tone coverage (`>= 0.75`).
- **POS-02 (Modal Color Awareness):** `generate_section_progression(key="D dorian", section="verse", bars=4, spice=0.35)` includes Dorian's characteristic `IV` (`G` containing natural `B`) tagged with `function="modal_color"` and explanation noting the Dorian major 6th color; `generate_section_progression(key="C lydian", section="floating", bars=4)` forbids `I` completely and highlights `II` (`D`, containing `#4` = `F#`).
- **POS-03 (Pin-Locked Inpainting):** `inpaint_progression("vi | ? | ? | V", key="C major")` keeps slot 0 = `vi` and slot 3 = `V` unchanged and fills slots 1–2 with smooth functional intermediates (e.g. `IV`, `ii` or `I`, `IV`).
- **POS-04 (Smooth Voice Leading):** `generate_chord_phrase("I | IV | V | I", key="C major", voicing="smooth")` produces strictly smaller average inter-chord L1 pitch movement than `voicing="close"` while preserving exact pitch classes in every bar.
- **POS-05 (Piano Roll Tone Roles):** Over a `Dm` chord (`{2, 5, 9}`) in `D dorian` (`D E F G A B C`), `D4` -> `"root"`, `F4`/`A4` -> `"chord_tone"`, `B4` -> `"modal_color"` (Dorian major 6th!), `E4`/`G4`/`C5` -> `"tension"` (9th/11th/7th), and `Eb4`/`F#4` -> `"outside"`.
- **NEG-01 (Invalid Section / Out-of-Range Params):** `generate_section_progression(section="bogus")` or `bars=0` or `spice=2.5` or `suggest_substitutes("I | V", slot_index=9)` raises `ValueError` fail-closed.
- **NEG-02 (Odd Time Signature Respect):** `generate_chord_phrase("i | IV | v", key="D dorian", bars="auto", time_sig="5/4")` generates 3 bars of `5.0` beats (`15.0` beats total, onsets at `0.0`, `5.0`, `10.0`), never truncating or misaligning to `4.0` beats/bar.

## 5. Verification Plan

1. `tests/test_wrk083_functional_harmony_and_tone_roles.py` covering `POS-01..05`, `NEG-01..02`, `harmony.*` CommandBus verbs + 1-step Undo, `♫ Chd` visual card/pin/substitute/from-melody Gesso interactions, and Piano Roll tone-role rendering.
2. Visual GPU PNG inspection (`read_file`) of:
   - `ƒ Lab` → `♫ Chd` upgraded Functional Harmony Studio (color-coded chord cards, pins, `"Why?"` explanation, 1-click substitutes, `From Mel`, `Smooth` voicing).
   - Piano Roll with `Mask` active in `D dorian` showing clear visual separation of Root / Chord Tone / Modal Color (`B`) / Tension (`E, G, C`) / Chromatic Outside (`Eb`) on both grid and notes + compact legend pill.
3. Ear-check WAV comparing `voicing="close"` vs `voicing="smooth"` on a Viterbi-harmonized melody.
4. `tools/gate.py` `7/7 PASS` + `--self-test` (`0` lamps, all edited files `<= 2000 L`).
