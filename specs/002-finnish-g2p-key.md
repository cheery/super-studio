# Spec 002: Finnish Syllabifier, IPA G2P & Auto Key-Detector (`engine/finnish.py`)
- **Status:** approved (`WRK-002`)

## Problem & Scope

In `~/daw` v1, two silent musical failures surfaced during real composition:
1. **`piano.daw` syllable cramming & wrong key:** 28 Finnish syllables were fed onto a 16-note vocal guide while the project key stayed at default `C` on an all-`C# major` melody, causing ACE-Step to rush, stutter, and drift harmonically.
2. **SVS 2.0 readiness:** Month 2's lightweight Finnish SVS (~50–100M) requires deterministic syllable segmentation and IPA phoneme sequences (preserving Finnish vowel length, geminate consonants, `ä/ö/y`, and `ng/nk` velar nasals) aligned to guide notes.

**Scope of `engine/finnish.py`:** Pure-Python stdlib linguistic & music-theory frontend providing:
1. Deterministic Finnish syllabifier (`syllabify_word`, `syllabify_text`);
2. Finnish orthographic → IPA grapheme-to-phoneme converter (`word_to_ipa`, `text_to_ipa`, `syllabify_with_ipa`);
3. Syllable-to-note alignment analyzer (`align_lyrics_to_notes`) flagging overflow before GPU renders;
4. Duration-weighted Krumhansl-Schmuckler key detector (`detect_key`).

**Explicit Non-Goals:** Neural forced alignment (handled in `WRK-005` on Modal), compound-word morphological dictionary lookup for ambiguous rare loanwords, or audio-waveform pitch tracking (handled by `engine/eval.py`).

## Contracts & Invariants

- **FIN-1 (Finnish CV & Diphthong Syllabification):**
  - Exactly one consonant starts each following syllable across `V C+ V` (`kat-ka-ra-pu`, `kon-sert-to`, `kis-sa`).
  - Long vowels (`aa..öö`) and closing diphthongs (`ai, ei, oi, ui, yi, äi, öi, au, eu, iu, ou, ey, iy, äy, öy`) remain in a single syllable; opening diphthongs (`ie, uo, yö`) stay together in the initial syllable and split as hiatus in non-initial syllables (`tie-to`, `huo-ne`, `yö-hön` vs. `pil-vi-en`, `äi-ti-en`).
  - Vowel hiatus splits cleanly (`pi-a-no`, `kaa-os`, `ha-lu-ai-sin`, `kuo-ri-äy-ri-äi-nen`).
  - Hyphens (`-`) and Finnish glottal apostrophes (`'`, e.g. `vaa'an`) act as explicit syllable boundaries.
- **FIN-2 (Phonological IPA Fidelity):**
  - Preserves exact vowel quality & length (`a -> ɑ`, `aa -> ɑː`, `ä -> æ`, `ää -> æː`, `ö -> ø`, `öö -> øː`, `y -> y`, `yy -> yː`).
  - Preserves geminate consonants (`kis-sa -> kisːɑ`, `pank-ki -> pɑŋkːi`) and Finnish velar nasal rules (`ng -> ŋː`, `nk -> ŋk`, `v -> ʋ`).
- **FIN-3 (Pre-Render Syllable Alignment Guard):**
  - Strips bracketed section tags (`[Chorus]`, `[Spoken Word]`) and punctuation before counting syllables.
  - Reports `status="exact"` when `syllables == notes`, `status="melisma_ok"` when `0 < syllables < notes`, `status="overflow_warning"` when `syllables > notes`, and `status="empty"` when either is empty.
- **FIN-4 (Key Detection Determinism):**
  - Duration-weighted 12-bin pitch-class histogram correlated against all 24 Krumhansl-Schmuckler major/minor profiles; returns `KeyEstimate` with `key`, `root`, `mode`, `tonic_pc`, `correlation`, `confidence`, `in_scale_ratio`, and top `runners_up`.
  - Raises `ValueError` on empty note sequences or out-of-range MIDI pitches.

## Worked Examples (Graduate Directly into `tests/test_finnish.py`)

- **POS-01 (Core Finnish Words & Tongue-Twisters):**
  - `"auto"` -> `("au", "to")`
  - `"kaaoksen"` / `"kaaos"` -> `("kaa", "os")`
  - `"katkarapukonsertto"` -> `("kat", "ka", "ra", "pu", "kon", "sert", "to")`
  - `"kuoriäyriäinen"` -> `("kuo", "ri", "äy", "ri", "äi", "nen")`
  - `"haluaisin"` -> `("ha", "lu", "ai", "sin")`
  - `"piano"` -> `("pi", "a", "no")`
  - `"pilvien"` -> `("pil", "vi", "en")`
  - `"yöhön"` -> `("yö", "hön")`
  - `"vaa'an"` -> `("vaa", "an")`
- **POS-02 (Finnish IPA G2P):**
  - `"yöhön"` -> `"yøhøn"` (syllables `("yø", "høn")`)
  - `"kissa"` -> `"kisːɑ"`
  - `"kangas"` -> `"kɑŋːɑs"`
  - `"pankki"` -> `"pɑŋkːi"`
  - `"äiti"` -> `"æiti"`
  - `"vaalea"` -> `"ʋɑːleɑ"`
- **POS-03 (Real `piano.daw` Melody Key Detection):**
  - Exact 30-note melody from `~/daw/projects/piano.daw` (pitches `[68, 66, 65, 68, 61, ...]` with durations) -> `detect_key()` returns `key == "C# major"` with `in_scale_ratio == 1.0`.
  - Minor melody (`A minor` triad/scale) -> `"A minor"`; `D minor` -> `"D minor"`.
- **POS-04 (Syllable-to-Note Alignment Guard):**
  - `"[Chorus]\nHiljainen huone"` (5 syllables) on 5 notes -> `status == "exact"`, zero warnings.
  - 28 Finnish syllables on 16 notes (`piano.daw` failure case) -> `status == "overflow_warning"` with non-empty warning message.
- **NEG-01 (Invalid Key Detection Inputs):**
  - `detect_key([])` raises `ValueError`.
  - Out-of-range MIDI pitch (`-1` or `128`) raises `ValueError`.
- **NEG-02 (Empty / Tag-Only Lyrics):**
  - `syllabify_text("[Chorus]\n   !!! ")` returns `[]` and `align_lyrics_to_notes("[Chorus]", notes)` returns `status == "empty"`.

## Blind Spots

- Rule-based Finnish syllabification does not perform morphological compound splitting on unhyphenated rare compounds whose internal boundary falls inside a consonant cluster or diphthong (e.g. `linja-auto` with hyphen works cleanly; unhyphenated `linjaauto` would group `aa`). Future optional compound lexicon can extend this without breaking the API.
- Krumhansl-Schmuckler key detection on very short (< 4 notes) or highly chromatic/modal melodies (Dorian/Phrygian) can confuse relative major/minor pairs; `runners_up` is exposed so the UI lets the composer pick among the top candidates in 1 click.
