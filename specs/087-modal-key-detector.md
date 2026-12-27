# SPEC-087 — 7-Mode Modal Key Detector (`detect_key` & `Key→#key`)

## Problem
`engine/finnish.py::detect_key()` previously scored only 24 Krumhansl–Kessler `major` and `minor` profiles, ignoring metric/bass/cadential tonic gravity and all five non-Ionian/Aeolian modes (`dorian`, `phrygian`, `lydian`, `mixolydian`, `locrian`). Clicking **`Key→#key`** on a genuinely modal phrase (e.g. `E phrygian` or `D dorian`) misclassified it as `E minor`, `C major`, or `A minor` and overwrote the Topbar `#k` mode selector.

## Contract

### 1. 7-Mode Evidence-Gated Detector (`engine/finnish.py::detect_key`)
- Signature: `detect_key(notes: Sequence[Any], *, include_modes: bool = True) -> KeyEstimate`
  - Fully backward-compatible with `detect_key(notes)` and `KeyEstimate` fields (`key`, `root`, `mode`, `tonic_pc`, `correlation`, `confidence`, `in_scale_ratio`, `runners_up`).
  - `mode` now spans `"major" | "minor" | "dorian" | "phrygian" | "lydian" | "mixolydian" | "locrian"`.
- **Structural Tonic Gravity (`anchor` + `bass_norm`)**:
  - Groups notes by onset beat (`start_beat` when present, else sequential index).
  - Weights the lowest pitch at each onset (bass / melody line) by metric strength (bar downbeats `mod 4 == 0` > half-bar `mod 2 == 0` > offbeats) and phrase framing (`first_pc`, `last_pc`, closed-frame `first_pc == last_pc`, and stepwise cadential arrival such as Phrygian `b2 -> 1`).
- **Strict Characteristic-Tone & Tonic-Dominance Gates for Non-Major/Minor Modes**:
  Because all 7 modes of a diatonic scale share identical pitch classes, a candidate `(tonic, mode)` in `{dorian, phrygian, lydian, mixolydian, locrian}` is eligible **only if**:
  1. **Tonic & Fifth Presence**: `h_norm[tonic] >= 0.15` (or polyphonic `h_norm[tonic] >= 0.10 and bass_norm[tonic] >= 0.20`) AND `h_norm[(tonic + fifth_iv) % 12] >= 0.03`.
  2. **Signature Color Tone Dominance** over the contrasting major/minor scale degree:
     - `dorian`: `nat6 (9) >= 0.04` AND `nat6 > b6 (8) * 1.5` AND minor 3rd `b3 >= 0.03, b3 >= 3`
     - `phrygian`: `b2 (1) >= 0.04` AND `b2 > nat2 (2) * 1.5` AND minor 3rd `b3 >= 0.03, b3 >= 3 * 0.6` (tolerates occasional Picardy `I`)
     - `lydian`: `#4 (6) >= 0.04` AND `#4 > nat4 (5) * 1.5` AND major 3rd `3 >= 0.03, 3 >= b3`
     - `mixolydian`: `b7 (10) >= 0.04` AND `b7 > nat7 (11) * 1.5` AND major 3rd `3 >= 0.03, 3 >= b3`
     - `locrian`: `b2 (1) >= 0.04` AND `b5 (6) >= 0.04` AND `b5 > p5 (7) * 1.8` AND minor 3rd `b3 >= 0.03, b3 >= 3`
  3. **Structural Anchor Beats Relative Major & Minor**: `tonic` must frame the phrase (`first_pc` or `last_pc`) with `anchor[tonic] >= 0.90 * max(anchor[rel_maj], anchor[rel_min])`, OR have dominant internal anchor `anchor[tonic] >= max(0.24, 1.25 * max(anchor[rel_maj], anchor[rel_min]))`.
- **Unified Score**:
  `score = corr + 0.28 * in_scale + (0.14 * anc + cad) * (in_scale ** 4) + prior`
  - Occam's Razor prior: `+0.05` for `major`/`minor`, `0.00` for `dorian`/`phrygian`/`lydian`/`mixolydian`, `-0.06` for `locrian`.
  - Scaling structural anchor by `in_scale ** 4` ensures strictly diatonic keys are never hijacked by a single out-of-scale cadence note.

## Worked Examples

### POS-01 — Modal Melodies & Chord Progressions Across All 5 Modes
- `E phrygian` (`[E, F, G, B, A, G, F, E]`, `i | II | vii | i` close or `smooth` VL, open ending on `F`, starting on `B -> E`, or Picardy `i | II | I | II | vii | i`) -> `"E phrygian"`.
- `D dorian` (`[D, F, A, B, A, G, F, D]`, `i | IV | i | IV`) -> `"D dorian"`.
- `F lydian` (`[F, A, B, C, B, A, G, F]`, `I | II | I | II`) -> `"F lydian"`.
- `G mixolydian` (`[G, B, D, F, E, D, F, G]`, `I | VII | IV | I`) -> `"G mixolydian"`.
- `B locrian` (`[B, C, D, F, E, D, C, B]`) -> `"B locrian"`.

### POS-02 — Zero False Modal Hallucinations on Major / Minor / Pentatonic Music
- `PIANO_DAW_NOTES` -> `"C# major"`, `starter phrase_piano` -> `"C major"`, `C major` ending on `G` -> `"C major"`, `Am | F | C | G` -> `"A minor"`, `E minor` (`E F# G B A G F# E`) -> `"E minor"`, `E` minor pentatonic (`E G A B D`) -> `"E minor"`.

### NEG-01 — Invalid / Empty Inputs Still Fail Closed
- `detect_key([])`, `detect_key([-1])`, `detect_key([128])` raise `ValueError`.
