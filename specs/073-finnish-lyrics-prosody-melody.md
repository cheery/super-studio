# SPEC-073 — Finnish Lyrics → Prosody Rhythm & Chord-Aware Melody Generator (`WRK-076`)

- **Card:** `WRK-076`
- **Status:** In Progress (2026-12-25)
- **Boundary:** Pure-stdlib Finnish prosody & chord-aware melody module (`core/lyrics_melody.py`, `G06` clean), fail-closed 1-step-Undo CommandBus verbs (`ui/cmd/phrase_voice_score.py`: `lyrics.to_melody`, `lyrics.reintonate`), and Phrase Editor Lyrics panel controls (`ui/gesso/{phrase_score,handlers_editors}.py`).

## Problem Statement

Writing 1:1 syllable-aligned vocal rhythms in the Piano Roll and then intonating every syllable to fit the song's chords/key is slow and error-prone. Real Finnish singing/speech connects syllables continuously inside each breath group (**100% legato, "yhteen pötköön"**) with breaths only at commas/line breaks, stresses word-initial syllables and long vowels/diphthongs, and often needs to be generated into a **specific beat span / selection** within a longer phrase rather than overwriting the entire phrase.

## Architecture & Invariants

1. **Pure-Stdlib Core (`core/lyrics_melody.py`, `G06` clean):**
   - `syllabify_finnish_prosody(text) -> list[SyllableSpec]`: exact Finnish syllabification matching `engine/finnish.py::syllabify_text` 1:1 (diphthongs, long vowels, consonant-cluster splitting), emitting `word_idx`, `syl_idx`, `is_word_start`, `is_heavy` (long vowel / diphthong / closed syllable), `breath_after` (`True` at `,`, `;`, `.`, `!`, `?`, `—`, `\n`), and `prosody_weight`.
   - **100% Legato Breath Groups ("yhteen pötköön"):** Inside every breath group, `note[i].end_beat == note[i+1].start_beat` (zero internal silent gaps!). Rests (`0.5–1.0` beat) appear only after `breath_after` boundaries.
   - **Chord & Key-Aware Contour Engine (`MELODY_CONTOURS = ("arch", "anthem", "conversational", "fall", "syncopated")`):**
     - Resolves active chord pitch classes per beat from `chord_spans` (sibling Track clips / Phrase Mask) with fallback to the project/bar key signature (`parse_scale_pcs`).
     - Places word-initial stressed syllables preferentially on chord tones / strong beats and keeps melodic leaps singable within the voice's comfort range (`low_midi..high_midi`, default `55..76`).
     - Deterministic PRNG seeded by `seed` so `Rnd` produces reproducible, auditionable variations.
   - **Selection / Span Splicing (`splice_notes_into_span`):**
     - `lyrics.to_melody <phrase_id> [contour=arch] [seed=42] [start=<b0>] [end=<b1>] [text="..."]`:
       - When `start`/`end` are omitted: fills `[0, core_beats)` cleanly (extending `length_bars` only if syllables need more space).
       - When `start`/`end` are provided (e.g. from active Piano Roll note selection or Grid Ruler span): replaces ONLY notes starting inside `[start, end)` and places the new 100%-legato syllable melody strictly within `[start, end)` without disturbing surrounding notes!
   - **Rhythm-Locked Re-Intonation (`reintonate_notes` / `lyrics.reintonate`):**
     - Preserves every note's exact `start_beat`, `dur_beats`, `syllable`, and `shells` 100% verbatim while generating fresh chord/key-fitting pitches for either the full phrase or ONLY the specified `indices=` / `[start, end)` selection!
2. **Zero `v1` Golden-Fixture Drift & Fail-Closed Validation:**
   - Adds zero new schema keys to `phrase` payloads (uses canonical `notes[].{start_beat, dur_beats, pitch, velocity, syllable}`).
   - Rejects empty lyrics, invalid contours, non-phrase targets, derived/immutable phrases, or invalid `start >= end` fail-closed without mutating the graph.

## Worked Examples (`POS` / `NEG`)

### `POS-01`: Full Phrase 100% Legato Finnish Prosody & Chord Lock
- **Input:** `text = "Saan DJ-kiellon, kannan sitä kuin mitalia"`, `key = "A minor"`, `contour = "anthem"`, `seed = 7`, `length_bars = 4`.
- **Expected:** Exact 1:1 syllable count matching `engine/finnish.py::syllabify_text` (`13` syllables); 0 gaps between syllables inside `"Saan DJ-kiellon"` and inside `"kannan sitä kuin mitalia"`; clean breath rest after the comma; stressed syllables land on A-minor scale/chord tones within vocal comfort range; all notes carry exact `syllable` labels.

### `POS-02`: Selection Span Splicing & Selection-Scoped Re-Intonation
- **Input:** 4-bar phrase with existing notes in Bars 1–2 (`[0, 8)`) and Bars 3–4 (`[8, 16)`). Run `lyrics.to_melody phr start=8 end=16 text="hiljainen yö"` then `lyrics.reintonate phr indices=4,5,6 seed=99`.
- **Expected:** Bars 1–2 notes are 100% untouched; Bars 3–4 receive exact legato notes for `"hil-jai-nen yö"` inside `[8, 16)`; `lyrics.reintonate` changes ONLY pitches of indices `4,5,6` while keeping their `start_beat`/`dur_beats` bit-identical and leaving all other notes untouched.

### `NEG-01`: Fail-Closed Invalid Inputs
- **Input:** `lyrics.to_melody phr contour=invalid`, `lyrics.to_melody phr start=8 end=4`, or `lyrics.to_melody empty_lyrics_phr` (with no `text=`).
- **Expected:** Fails closed with clear `ValueError` and zero graph mutation (`content_hash` unchanged).
