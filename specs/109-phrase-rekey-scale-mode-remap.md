# SPEC-109: Diatonic `phrase.rekey` Scale & Mode Remapper + Gesso Source/Target Key Picker (`WRK-132`)

## Problem

Musicians frequently want to audition an existing melody or accompaniment phrase in a different key **and** mode — for example, remapping notes from **`D minor`** to **`G major`** (or `C major` → `C minor`, `A minor` → `D dorian`) to hear how a motif feels in bright major vs. moody minor. Previously Super Studio only offered chromatic transposition (`phrase.transpose` / `note.transpose` / `Shift+↑/↓`), which shifts `D minor` by `+5` semitones into `G minor` rather than remapping scale degrees onto `G major`.

## Architecture & Invariants

1. **Pure-stdlib Core (`core/rekey.py`, `G06` clean):**
   - Exposes `REKEY_ROOTS` (12 canonical pitch-class labels: `C, C#, D, Eb, E, F, F#, G, Ab, A, Bb, B`), `REKEY_MODES` (the 7 diatonic modes from `SCALE_INTERVALS`: `major, minor, dorian, phrygian, lydian, mixolydian, locrian`), `format_key_signature(root, mode)`, `scale_note_names(key)`, `nearest_root_shift(src_root, dst_root)`, `rekey_pitch(pitch, from_key, to_key, *, octave_shift=0, accidental_mode="preserve")`, and `rekey_phrase_payload(payload, from_key, to_key, *, octave_shift=0, accidental_mode="preserve", name="")`.
   - **Tonic shift:** Uses nearest signed root interval `raw = (dst_root - src_root) % 12; shift = raw if raw <= 6 else raw - 12` (range `[-5, +6]`), plus optional `octave_shift ∈ [-2, +2]` (`±12` semitones). For `D minor → G major`, `shift = +5` (`D4 → G4`); for `D minor → C major`, `shift = -2` (`D4 → C4`).
   - **Diatonic degree mapping:** Every pitch `p` in `from_key`'s 7-note scale (`rel = p - src_root`, `oct = rel // 12`, `pc = rel % 12`, `deg = src_scale.index(pc)`) maps bijectively to `src_root + shift + oct * 12 + dst_scale[deg] + octave_shift * 12` (clamped to `[0, 127]`).
   - **Chromatic / borrowed accidentals (`accidental_mode="preserve"`):**
     - Find lower adjacent scale degree `deg_lo` in `src_scale` (`src_lo < pc < src_hi`).
     - If `pc == dst_scale[deg_lo]` (e.g. harmonic-minor leading tone `C#` = `11` in `D minor` matching `F#` = `11` in `G major`, or raised 6th `B` = `9` matching `E` = `9`, or borrowed major 3rd `F#` = `4` matching `B` = `4`), map cleanly to `dst_scale[deg_lo]`.
     - Else if `dst_hi - dst_lo == 2` and `src_lo == dst_lo` (shared whole-step gap, e.g. `b2` or `#4/b5`), preserve the chromatic inflection at `dst_lo + 1`.
     - Otherwise snap cleanly to `dst_lo` (or `dst_hi` if strictly closer).
     - `accidental_mode="snap"` snaps every non-diatonic pitch to the nearest target scale degree.
   - **Payload preservation:** Preserves note timing (`start_beat`, `dur_beats`), `velocity`, `syllable`, `shells`, `lyrics_text`, `language`, `time_sig`, `length_bars`, `lead_in_beats`, `tail_beats`, `view_mode`, and updates any bar-1 `key_changes` entry to `to_key` (only if `key_changes` already existed). Never mutates the input payload.

2. **Command Bus & Live Provenance (`engine/runner_procedural.py`, `ui/server.py`, `ui/cmd/procedural_lab.py`):**
   - Command syntax:
     `phrase.rekey <phrase_id> from="<Key>" to="<Key>" [octave_shift=0] [in_place=false] [replace_id=<id>] [name="..."]`
   - **`in_place=false` (default):** Derives an immutable live DAG node (`command="phrase.rekey"`, `inputs={"phrase": src.id}`, `params={"from_key": ..., "to_key": ..., "octave_shift": ..., "accidental_mode": ...}`). Editing the source phrase or calling `phrase.edit_derivation <id> to_key="A major"` recomputes automatically and cascades downstream.
   - **`in_place=true`:** Mutates an editable phrase's notes in 1 atomic Undo step (fails closed with `TypeError` on read-only / derived phrases).

3. **Gesso Studio UI (`ui/gesso/rekey_modal.py`, `ui/gesso/phrase_score.py`, `ui/gesso/proc_fx_editor.py`, `ui/gesso/app_lifecycle.py`):**
   - **`Re-Key` button (`btn_pr_rekey`)** in Phrase Editor's Piano Roll header (and `Re-Key…` item in Phrase right-click context menu).
   - **Source/Target Key Picker Modal (`show_rekey_modal`):**
     - **Source (`From`):** Root dropdown (`C..B`) + Mode dropdown (`major..locrian`) + `✦ Detect` button (runs `engine.finnish.detect_key` on the phrase's notes).
     - **Target (`To`):** Root dropdown + Mode dropdown + `⇅ Swap` button + Octave shift (`−1`, `0`, `+1`).
     - **Live 7-note scale mapping preview:** Shows both scales side-by-side (`D E F G A Bb C` → `G A B C D E F#`) and signed semitone shift (`+5 st`).
     - **Actions:** `Apply to Phrase` (`in_place=true`, 1-step Undo, disabled if phrase is derived/read-only), `✦ Derive Copy` (creates live `phrase.rekey` DAG child and opens it in Phrase Editor with the live `ƒ REKEY` strip), and `Close` (`Esc`).
   - **Live `ƒ REKEY` Strip (`proc_fx_editor.py`):** When viewing any `phrase.rekey` derived phrase, displays live inline `From` / `To` / `Oct` controls above the Piano Roll so musicians can flip keys in real time and audition with `Space`.

## Worked Examples (`POS` / `NEG`)

### POS-1: `D minor` → `G major` diatonic melody remap
- Input notes in `D minor`: `[D4(62), E4(64), F4(65), G4(67), A4(69), Bb4(70), C5(72), D5(74)]`
- `from_key="D minor"`, `to_key="G major"`, `octave_shift=0`:
  - `root_shift = +5` (`D4 → G4`).
  - Output notes: `[G4(67), A4(69), B4(71), C5(72), D5(74), E5(76), F#5(78), G5(79)]`.
  - Round-trip back `G major` → `D minor` recovers exact `[62, 64, 65, 67, 69, 70, 72, 74]`.

### POS-2: `D minor` → `C major` nearest-register shift & harmonic-minor leading tone
- Input: `[C4(60), C#4(61), D4(62), F4(65), G#4(68)]`
- `from_key="D minor"`, `to_key="C major"`:
  - `root_shift = -2` (`D4 → C4`, not jumping up +10 to `C5`).
  - `C4(60)` (deg 6) → `B3(59)`; `C#4(61)` (raised leading tone) → `B3(59)`; `D4(62)` → `C4(60)`; `F4(65)` (min 3rd) → `E4(64)` (maj 3rd); `G#4(68)` (`#4`) → `F#4(66)` (`#4` of C major).

### POS-3: Live DAG derivation & `phrase.edit_derivation`
- `phrase.rekey p1 from="D minor" to="G major"` creates derived node `p2` (`origin.command == "phrase.rekey"`).
- `phrase.edit_derivation p2 to_key="A dorian"` updates `p2` in place in 1 Undo step; modifying `p1` and recomputing cascades into `p2`.

### NEG-1: Invalid key or read-only `in_place=true` fails closed
- `phrase.rekey p1 from="H major" to="G major"` raises `ValueError` (unknown root `H`).
- `phrase.rekey p_derived from="D minor" to="G major" in_place=true` raises `TypeError` (cannot mutate immutable derived node in place — use derived copy or thaw first).
