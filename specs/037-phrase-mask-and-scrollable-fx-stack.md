# SPEC-037 — Phrase Mask ("Fraasimaski") in Phrase Editor & Scrollable `ƒ FX` Stack in `ƒ Lab`

- **Work Card:** `WRK-043`
- **Status:** Verified (shipped)
- **Seams:** `core/procedural.py`, `core/__init__.py`, `ui/commands.py`, `ui/gesso_app.py`

## 1. Goals

### A. Phrase Mask ("Fraasimaski") in Phrase Editor Piano Roll
Let a composer choose any existing `phrase` (typically a chord progression like `Am | F | C | G`) as a live time-varying **Phrase Mask** while drawing notes in the Phrase Editor Piano Roll:
- **Octave-Equivalent Pitch-Class Allowance**: At beat `t` (wrapped modulo the mask phrase length so a 4-bar chord progression cleanly masks an 8-bar melody), pitch `p` is allowed iff `(p % 12)` belongs to the active pitch classes of the mask phrase at beat `t`. Octave shifts up or down are freely allowed; non-chord pitches and silent mask rests are strictly blocked.
- **Legato Gate-Breath Bridging**: Sustained mask notes (`dur >= 1.0` beat, e.g., `phrase.chords` with `gate=0.95` where `dur = 3.8` in a 4-beat bar) bridge small trailing gate breaths (`<= 0.30` beat) cleanly to the next onset or bar boundary so chords cover the full bar without artificial slivers, while genuine rests (`>= 0.5` beat) stay masked out.
- **Visual Highlighting**: Allowed `(beat, pitch)` zones illuminate across all octaves in translucent emerald/teal, with exact source chord pitches slightly brighter as subtle reference ghosts, and forbidden zones darkened.
- **Strict Interactive Enforcement**:
  - **Add note (click empty grid)**: strictly blocked when `not phrase_mask_is_allowed(mask, beat, pitch)` (zero mutation + clear status hint); allowed notes clamp duration via `phrase_mask_max_dur`.
  - **Move note (drag)**: vertical drag snaps smoothly to `phrase_mask_nearest_pitch` across allowed chord tones & octaves; horizontal drag rejects forbidden `(beat, pitch)` placements.
  - **Resize note (drag right edge)**: clamps end beat to `phrase_mask_max_dur` so notes don't bleed into a bar where that pitch class leaves the chord.

### B. Scrollable `ƒ FX` Stack in `ƒ Lab`
- Enable `capture_wheel=True` on `lab_fx_rack` and `lab_palette` hit regions.
- Compute dynamic vertical card layout across all modules in `block["fx"]` (no fixed 4-card cap), adding compact `▲`/`▼` scroll buttons and a subtle right-edge scroll thumb whenever stacked modules exceed viewport height.

## 2. Worked Examples (POS & NEG)

### POS-01 — Chord Progression Mask Allows Chord Tones Across All Octaves
- Mask phrase: `Am` `[A3=57, C4=60, E4=64]` on beats `[0, 3.8)` (`gate=0.95`), `F` `[F3=53, A3=57, C4=60]` on beats `[4, 7.8)`.
- At beat `0.0` (and `3.9`, bridged cleanly across the `0.2`-beat gate breath):
  - `C5 (72)`, `E3 (52)`, `A5 (81)` → **ALLOWED** (`True`).
  - `F4 (65)`, `G4 (67)`, `B4 (71)` → **BLOCKED** (`False`).
- At beat `4.0` (`F` chord):
  - `F4 (65)`, `A4 (69)`, `C6 (84)` → **ALLOWED** (`True`).
  - `E4 (64)` → **BLOCKED** (`False`).
- At beat `8.0` (wraps modulo 8 beats back to `Am`):
  - `E5 (76)` → **ALLOWED** (`True`).

### POS-02 — Duration Clamping Across Chord Change
- At beat `3.0` on `E4 (64)`: `phrase_mask_max_dur(mask, 3.0, 64, requested_dur=2.0)` → `1.0` (stops at beat `4.0` where `E` leaves the chord).
- At beat `3.0` on `C4 (60)`: `phrase_mask_max_dur(mask, 3.0, 60, requested_dur=2.0)` → `2.0` (`C` is common to both `Am` and `F`!).

### NEG-01 — Genuine Rest in Mask Blocks Drawing
- Mask phrase has `C4` on `[0, 2)` and silence on `[2, 4)`.
- `phrase_mask_is_allowed(mask, 2.5, 60)` → `False`; `phrase_mask_nearest_pitch(mask, 2.5, 60)` → `None`.
- Clicking Piano Roll at `(beat=2.5, pitch=60)` adds zero notes.
