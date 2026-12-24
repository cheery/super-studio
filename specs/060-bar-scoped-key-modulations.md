# SPEC-060 — Bar-Scoped Key Signature Modulations (`key_changes`, `WRK-067`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-067`
- **Owner:** Pure Core (`core/kinds.py`, `core/notation.py`, `core/interchange.py`) + Studio UI (`ui/notation_draw.py`, `ui/cmd/phrase_voice_score.py`, `ui/cmd/interchange.py`, `ui/gesso/{phrase_score,score_roll,handlers_editors,handlers_input}.py`)

## Problem

Songs frequently modulate mid-composition (e.g. Verse in `Eb major`, Bridge in `C minor`, final Chorus up a whole step in `F major`). Previously, Super Studio only supported one constant key per project (`#project.key`) or per Score (`score.key`), forcing composers either to split songs into separate Scores or to read/write modulated passages with wrong scale-degree shading and cluttered bar accidentals.

## Contract & Invariants

1. **Zero `v1` Golden-Fixture Hash Drift (`core/kinds.py`)**:
   - Both `phrase` and `score` accept optional `key_changes: list[{"bar": int, "key": str}]` where `bar >= 1` (1-indexed musical bar) and `key` is validated by `parse_key_signature()`.
   - When empty (`[]` or absent), `key_changes` is **omitted** from normalized payloads so existing `v1` projects and golden fixtures preserve bit-exact `content_hash` values.
   - Duplicate `bar` entries, `bar < 1`, non-integer `bar`, or invalid `key` strings raise `PayloadValidationError`. Entries are canonically sorted by ascending `bar`.
2. **Pure Per-Bar Key Resolution & Engraving (`core/notation.py`, `G06` clean)**:
   - `resolve_key_at_bar(bar_idx_0, base_key, key_changes)` returns the latest modulation with `bar <= bar_idx_0 + 1` (or `base_key` if none).
   - `engrave_phrase_to_measures(..., key_changes=...)` sets each `EngravedMeasure.key_info` to that bar's active `KeySignatureInfo`, spells pitches in that bar using `m_key`, and sets `EngravedMeasure.key_change_from` on any bar (`bar_idx > 0`) whose key differs from the previous bar.
   - `EngravedStaff.key_info` reflects Bar 1's effective key (honoring a `bar=1` entry in `key_changes` if present).
3. **Sheet Music Drawing & Click-to-Pitch Mapping (`ui/notation_draw.py`)**:
   - On any measure with `key_change_from is not None`, `draw_engraved_staff()` renders a double barline, cautionary natural (`♮`) cancellations when canceling prior sharps/flats, the new key's `♯`/`♭` signature inside the measure's left edge, and a compact key tag next to the bar number, offsetting beat-0 noteheads cleanly past the inline key signature.
   - `StaffRenderOutput.screen_to_beat_and_midi(sx, sy, staff)` resolves the clicked bar's `EngravedMeasure.key_info`, so clicking staff lines after a modulation automatically inserts pitches in the new key.
4. **MusicXML 4.0 & Vector PDF 1.4 Export (`core/interchange.py`)**:
   - `export_musicxml()` emits `<barline location="left"><bar-style>light-light</bar-style></barline>` and `<attributes><key><fifths>...</fifths><mode>...</mode></key></attributes>` at modulating bars and spells XML `<pitch>` alterations using that measure's `key_info.fifths`.
   - `export_sheet_pdf()` opens each system with its starting bar's active key signature and renders inline double barlines + new key signatures at mid-system modulations.
5. **Piano Roll & Score Roll Per-Bar Scale Shading + Controls (`ui/cmd/`, `ui/gesso/`)**:
   - `CommandBus` verbs `score.set_key_change <score_id> bar=<N> [key="<Key>" | clear=true | clear_all=true]` and `phrase.set_key_change <phrase_id> bar=<N> [key="<Key>" | clear=true | clear_all=true]` mutate `key_changes` atomically with Undo/Redo.
   - Both Phrase Piano Roll and Score Roll shade pitch rows per bar-region according to each region's active scale, draw a vertical modulation guide line at modulating barlines, and display compact `B<n> · <Key>` pills on the bar ruler.
   - Score Editor exposes a compact `Mod B<n>` stepper + key dropdown (`sc_mod_key_sel`) in the Inspector bar (plus clicking any bar on the Score Roll ruler selects that bar for modulation).

## Worked Examples

### POS-01: Bar-5 Modulation `C major -> F major` in Engraving & Click-to-Pitch
- **Given** an 8-bar phrase with `key="C major"` and `key_changes=[{"bar": 5, "key": "F major"}]` containing `Bb4` (MIDI 70) in Bar 1 and Bar 5.
- **When** `engrave_phrase_to_measures(...)` runs.
- **Then** Bar 1 (`bar_idx=0`) spells `Bb4` with explicit flat accidental `"b"` (`key_info.fifths == 0`, `key_change_from is None`), while Bar 5 (`bar_idx=4`) has `key_info.fifths == -1`, `key_change_from.fifths == 0`, spells `Bb4` with `accidental == ""` (covered by the new 1-flat key signature), and clicking treble line 3 (step 4) in Bar 5 returns MIDI `70` (`Bb4`) vs MIDI `71` (`B4`) in Bar 1.

### POS-02: MusicXML 4.0 & Vector PDF Export Mid-Song Modulation
- **Given** a Score with `key="Eb major"` and `key_changes=[{"bar": 5, "key": "G major"}]`.
- **When** exported via `export_musicxml()` and `export_sheet_pdf()`.
- **Then** MusicXML measure 1 contains `<fifths>-3</fifths>`, measure 5 contains `<bar-style>light-light</bar-style>` and `<fifths>1</fifths>`, and PDF output is valid `%PDF-1.4` bytes with system 2 opening in 1-sharp G major.

### POS-03: CommandBus & UI Score Roll / Piano Roll Modulation Editing + Undo
- **Given** an editable Score and Phrase in Gesso headless UI.
- **When** executing `score.set_key_change <sc> bar=5 key="F major"` and `phrase.set_key_change <ph> bar=3 key="D minor"`.
- **Then** `key_changes` persists on canonical nodes, Score Roll & Phrase Piano Roll render cleanly with per-bar scale shading and ruler badges, and `history.undo` removes `key_changes` completely (restoring the original `content_hash`).

### NEG-01: Invalid `key_changes` Fail Closed (`PayloadValidationError`)
- **Given** `key_changes=[{"bar": 0, "key": "C major"}]`, duplicate `bar=3`, or `key="H# lydian-invalid"`.
- **Then** `normalize_payload("score", ...)` and `normalize_payload("phrase", ...)` raise `PayloadValidationError` and `score.set_key_change` / `phrase.set_key_change` return `ok=False`.

### NEG-02: Empty `key_changes` Causes Zero `v1` Hash Drift
- **Given** the frozen `v1` golden project fixtures in `tests/fixtures/projects/`.
- **Then** all expected node `content_hash` values match bit-for-bit unchanged.
