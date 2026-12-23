# SPEC-048: Finnish SVS Prosody & Word-Boundary Clarity (`WRK-050`)

- **Status:** Verified (shipped 2026-12-23)
- **Card:** `WRK-050`
- **Shared seam:** `engine/finnish.py` ↔ `engine/svs_planner.py` ↔ `ui/gesso/phrase_score.py`

## Problem

Real Finnish songwriting in Super Studio (`musiikki_elaa`, `kesy_kissa`) revealed three recurring vocal-diction artifacts on legato vocal phrases:

1. **Cross-word vowel-onset smearing (`"ja esteet"` → `"nesteet"`, `"kun aamu"` → `"ku-naa-mu"`):** `engine/svs_planner.py` previously discarded all word-boundary metadata (`is_word_start`, punctuation, apostrophe hiatus). When touching legato notes crossed a word boundary into a vowel-initial word, continuous `uv_mask = 1.0` + continuous portamento caused `finnish_svs_v2` to coarticulate/resyllabify the preceding coda or vowel straight into the new word instead of articulating a Finnish glottal onset (`[ʔ]`).
2. **Blurry Finnish phonemic quantity (`tuli` vs `tuuli` vs `tulli`, `opetat` vs `opettaa`):** Internal short vs. long vowels on equal touching notes received identical durations, and geminate consonants (`ll`, `ss`, `kk`, `tt`) capped at `0.35 × note_dur` compressed too close to singletons on eighth-note passages.
3. **Missing gentle composer feedback:** Phrase Editor's Lyrics panel only flagged raw `< 145 ms` syllable speed, giving no gentle hint for cramped long-vowel/geminate quantity or visual confirmation that legato vowel-initial word boundaries are automatically protected.

## Contract

### 1. Word-Boundary Metadata & Prosody Analyzer (`engine/finnish.py`)
- `extract_lyric_word_tokens(text: str) -> list[LyricWordToken]` preserves exact word parity with `extract_lyric_words(text)` while recording inter-word punctuation/newline pause metadata (`preceded_by_pause_punct`, `pause_strength ∈ {"none", "minor", "major"}`).
- `SyllableNotePair` keeps 100% backwards-compatible positional fields while exposing optional metadata (`word_index`, `is_word_start`, `is_word_end`, `preceded_by_pause_punct`, `has_long_vowel`, `has_geminate`, `starts_with_vowel`, `has_apostrophe_hiatus`).
- `analyze_finnish_prosody(lyrics_text: str, notes: Sequence[Any], *, bpm: float = 120.0) -> ProsodyReport` runs deterministically in `< 1 ms` with zero ML dependencies and surfaces non-blocking `ProsodyHint` items:
  - `fast_syllable` (`warn`): note `< 145 ms`
  - `cramped_quantity` (`warn`): long vowel or geminate syllable on note `< 185 ms`
  - `quantity_inversion` (`info`): non-final short open syllable held `>= 2.5×` longer (and `>= 450 ms`) than an adjacent long-vowel syllable in the same word
  - `glottal_boundary` (`info`): touching legato join (`gap < 60 ms`) into a vowel-initial new word or apostrophe hiatus (`vaa'an`), confirming automatic glottal-onset protection.

### 2. Score-to-Frame Planner (`engine/svs_planner.py`)
- Preserves per-syllable word-boundary & apostrophe-hiatus metadata (`_SyllableGroup`) and applies clarity rules **independent of `humanize`** (so `expression_mode="flow"` with `humanize=0.0` benefits identically to `expression_mode="humanize"`), controlled by `word_boundary_clarity: bool = True`.
- **Glottal onset micro-gap (`<sil>`, `uv_mask = 0.0`, `f0_hz = 0.0`):**
  - Inserted ONLY on touching legato joins (`gap < 60 ms`, non-melisma) when `is_word_start and not onset` (vowel-initial word, e.g. `"ja esteet"`, `"kun aamu"`) or `has_apostrophe_hiatus` (`"vaa'an"`): `~70–90 ms` (`6–8` BigVGAN frames — ear-verified on `finnish_svs_v2` to stay cleanly above the `25–45 ms` phantom-stop-closure zone!).
  - NEVER inserted inside a word before a post-geminate syllable (`"tulli"`, `"kissa"`, `"opettaa"` keep seamless geminate closure!).
  - Punctuation/line-break legato micro-breath: `~85 ms` (`minor`: `, ; : \n`) or `~105 ms` (`major`: `. ! ?`), carved gently from the preceding note's tail while preserving a `>= 80 ms` vowel / `>= 42 ms` consonant floor (`BUG-014` invariant preserved).
  - Word-final consonant release before a new word's consonant onset (`"opetat ja"`, `"kun koulutat"`): clean `~68 ms` `<sil>` separation when both notes are `>= 360 ms`, preventing stop/nasal deletion across words.
- **Finnish quantity weighting:**
  - Geminate consonants (`sː, tː, kː, pː, lː, nː, mː, rː, ŋː`) receive `~2.1–2.4×` singleton duration (cap raised to `0.48 × note_dur`, cross-syllable straddle up to `0.075 s` into a same-word post-geminate syllable).
  - Short vs. long vowels contrast clearly across both internal and phrase-final syllables (`dur(uː in tuuli) > dur(u in tuli) > dur(u in tulli)`, and word-final short vowel + stop before rest releases crisply vs. sustained long vowel).

### 3. Phrase Editor Gentle Hints (`ui/gesso/phrase_score.py`)
- Vocal phrases render a single non-blocking status banner beneath `IPA:` prioritized as: alignment overflow (`red`) → `fast_syllable` / `cramped_quantity` (`amber`) → `glottal_boundary` / `quantity_inversion` (`teal/slate info`), with zero layout shift.

## Worked Examples

### POS-01: Legato Vowel-Initial Word Boundary (`"ja esteet"` & `"kun aamu"`)
- **Input:** Touching `0.50 s` legato notes (`[0.4..0.9, 0.9..1.4, 1.4..1.9]`) with `"ja esteet"` and `"kun aamu"`, `humanize=0.0` (`flow` mode).
- **Expected:** `plan_phrase_frames` inserts `5–9` `<sil>` frames (`uv_mask == 0`, `f0_hz == 0`, `60–105 ms`) strictly at the word boundary (`ja | es`, `kun | aa`), breaking cross-word F0 portamento without triggering phantom stop closures while keeping all consonants `>= 30 ms`.

### POS-02: 3-Way Finnish Minimal Pair Quantity (`"tuli"` vs `"tuuli"` vs `"tulli"`)
- **Input:** Two equal touching `0.50 s` notes (`[0.4..0.9, 0.9..1.4]`) for each of `"tuli"`, `"tuuli"`, `"tulli"`.
- **Expected:**
  - `frames(uː in tuuli) > frames(u in tuli) > frames(u in tulli)`
  - `frames(lː in tulli) >= 1.8 * frames(l in tuli)`
  - Zero `<sil>` glottal break between `tul` and `li` in `"tulli"` (same-word geminate stays seamless).

### POS-03: `"opetat ja koulutat"` Stop-Release & Punctuation Legato Micro-Breath
- **Input:** Touching `0.45 s` notes with `"opetat ja koulutat"` and `"Hiljainen huone, yöhön jää"`.
- **Expected:** Clean `<sil>` micro-release between `tat | ja` (`~23 ms`) and punctuation micro-breath after `huone,` (`~35–65 ms`), with every phoneme `>= 30 ms`.

### NEG-01: Mid-Word Geminates, Melisma & Instrument Voices
- **Input:** `"kissa"`, `"tulli"`, melisma extension (`2` syllables on `4` notes), or an `instrument` voice in Phrase Editor.
- **Expected:** Zero spurious glottal `<sil>` breaks inside `"kissa"`/`"tulli"` or across melisma notes; Phrase Editor suppresses vocal prosody banners for instrument voices without lyrics.
