# SPEC-091: Stochastic Polyphonic Voice Separator (`core/voice_separation.py` & `phrase.split_voices`)

## 1. Goal & Heritage

Port and fix Henri's stochastic local-search MIDI voice-separation algorithm (`voice_separation.c`, originally written for his prior music applications) into Super Studio's pure-stdlib core (`core/voice_separation.py`), expose it as an atomic 1-step-Undo CommandBus verb (`phrase.split_voices`), and add a 1-click Gesso trigger in the Phrase Editor and DAG right-click context menu.

## 2. Bugs Fixed from the Legacy C Implementation

1. **Cross-penalty array indexing corruption (`position0[v]` vs `voice0[k++]`):** Legacy C packed active voice IDs at `voice0[k]` (`0..n-1`) but wrote pitches into `position0[v]` (raw voice index), sorting `voice0` against uninitialized stack memory whenever lower voices were inactive. Fixed by packing both `(voice_id, mean_pitch)` consistently and sorting deterministically by `(mean_pitch, voice_id)`.
2. **Stale/mismatched active voice sets in crossing check:** Compare only voices active in both the prior slice (`links`) and candidate slice (`cands`), with deterministic tie-breaking on equal pitches so unisons never trigger spurious `1.0` crossing penalties.
3. **Division-by-zero / `NaN` propagation:** Guard `max_duration <= 1e-9` (chord penalty), `prev_duration <= 1e-9` (overlap penalty), and `onset - min_offset <= 1e-9` (gap penalty).
4. **Out-of-bounds write when `max_voices <= 1`:** `random_neighbour` previously incremented `voice_index` to `1` when `max_voices == 1`. Fixed with explicit short-circuit for `max_voices <= 1`.
5. **Spurious gap penalty on unused voices:** Legacy C initialized `offsets[v] = onset[0]` for all voices, penalizing fresh voice entries on later slices as if they had been silent since beat 0. Fixed by tracking `has_played[v]` (`links[v] >= 0`) so only previously active voices incur gap penalties.
6. **Unsorted note streams:** Input notes are sorted stably by `(onset, pitch, offset)` internally and mapped back to caller indices on return, preventing broken slice grouping on unsorted MIDI / Piano Roll notes.
7. **Arbitrary voice numbering & empty slots:** Output voices are pruned of empty slots and ordered cleanly from **highest mean pitch to lowest mean pitch** (`Soprano / Alto / Tenor / Bass` or `Voice 1..K`).

## 3. Core Pure-Stdlib Contract (`core/voice_separation.py`, `G06` clean)

- `VoiceSeparationConfig`:
  - `max_voices: int = 6` (`>= 1`, clamped to `[1, 16]`)
  - `pitch_penalty: float = 1.0`
  - `gap_penalty: float = 0.5`
  - `chord_penalty: float = 1.0`
  - `overlap_penalty: float = 1.0`
  - `cross_penalty: float = 1.0`
  - `chord_spread: float = 0.0` (beats; notes starting within `chord_spread` share a chord ID inside a slice)
  - `pitch_lookback: int = 2` (EMA lookback chords: `0.8 * p + 0.2 * prev`)
  - `seed: int = 0` (32-bit LCG PRNG `a=1664525, c=1013904223, m=2^32`)
  - `restarts: int = 1` (optional multi-start per slice keeping lowest total cost)
- `separate_voices(onsets, offsets, pitches, config=..., monitor=None) -> list[list[int]]`
  - Returns non-empty voice index lists ordered from highest mean pitch to lowest mean pitch; every input note index `0..N-1` appears in **exactly one** voice (exact partition).
- `voice_role_labels(n_voices: int) -> list[str]`:
  - `1 -> ["Voice 1"]`
  - `2 -> ["Upper", "Bass"]`
  - `3 -> ["Soprano", "Inner", "Bass"]`
  - `4 -> ["Soprano", "Alto", "Tenor", "Bass"]`
  - `>= 5 -> ["Voice 1", ..., "Voice N"]`
- `split_phrase_into_voices(payload, *, base_name, existing_names=(), config=...) -> list[tuple[str, dict]]`
  - Preserves `time_sig`, `length_bars`, `key_changes`, `shells` (omitting empty optional fields for zero `v1` hash drift), and produces collision-free names like `"Varjo (Soprano)"`, `"Varjo (Inner)"`, `"Varjo (Bass)"`.

## 4. CommandBus, Live Provenance DAG & Gesso UI Contract

- **Command:** `phrase.split_voices <phrase_id> [max_voices=6] [seed=0] [chord_spread=0.0] [derived=true|false] [keep_orig=true|false]`
  - Fail-closed if `<phrase_id>` is not a `phrase` or has `0` notes.
  - By default (`derived=true`), creates 1 **live provenance-derived `phrase` node** per non-empty voice via `graph.derive("phrase.split_voice", inputs={"phrase": pid}, ...)` in **1 atomic Undo step** (matching `phrase.harmonize` / `phrase.arpeggiate` / `render`):
    - Editing the source phrase automatically marks all derived voice phrases (and any downstream `Realization` takes) **stale** (`↻`).
    - Recomputing (`node.recompute` / `↻ Recompute`) re-runs `extract_single_voice_phrase()` on the updated source notes and refreshes every voice cleanly without crashing even if the voice count shrinks.
    - `node.thaw` lets the musician detach any single voice into a standalone editable copy at any time.
  - Keeps original phrase untouched by default (`keep_orig=true`); passing `derived=false` creates detached editable copies instead.
  - Returns `data={"source_phrase_id": ..., "voice_phrase_ids": [...], "voice_count": K, "note_counts": [...], "derived": bool}`.
- **Gesso UI:**
  - **Phrase Editor Toolbar (`ui/gesso/variations.py`):** Compact `≡ Voi` / `≡ Voices` button (`btn_pr_split_voices`) right beside `✎ Paint` / `✂ Cut` (uses verified DejaVuSans glyph `≡`, zero tofu boxes).
  - **DAG Right-Click Context Menu (`ui/gesso_app.py`):** `≡ Split Voices` action on any `phrase` node.

## 5. Worked Examples (`POS` / `NEG`)

- **POS-1 (3-voice gothic counterpoint, e.g. *Varjo ilman miekkaa*):** 92 notes on 1 track (22 low bass whole notes `C3..A3`, 22 middle whole notes `C#4..A4`, 48 moving soprano notes `E4..F5`). `separate_voices(..., max_voices=4)` cleanly recovers 3 exact voices (`48`, `22`, `22` notes) ordered `Soprano → Inner → Bass` with `0` dropped notes and `0` notes misassigned across registers.
- **POS-2 (Staggered solo beat-2 soprano note):** Beat 0 has `[D3(4b), D4(4b), D5(1b)]`, beat 1 has solo `C#5(1b)`. Because `C#5` is `1` semitone from the soprano voice's `D5` (vs `11` semitones from `D4` and `23` from `D3`), stochastic local search assigns `C#5` to Soprano even though it plays alone on beat 1.
- **POS-3 (Atomic 1-step Undo):** Running `phrase.split_voices p1 max_voices=4` creates 3 voice phrases; a single `undo` removes all 3 cleanly and leaves `p1` untouched.
- **NEG-1 (Empty phrase / non-phrase node):** `phrase.split_voices` fails closed (`ok=False`) without mutating the graph or pushing an Undo frame.
- **NEG-2 (Degenerate `max_voices=1` or zero-duration note):** `separate_voices` returns 1 single voice containing all notes with zero crashes, zero out-of-bounds errors, and zero `NaN` costs.
