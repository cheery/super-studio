# SPEC-036 — `ƒ Lab` Interactive Cut Tool, Universal Voicing/Octave Shaper, Stackable Block FX Rack & Inline Chords/Euclidean Editors

- **Work Card:** `WRK-042`
- **Status:** Verified (shipped)
- **Supersedes / Extends:** `SPEC-035` (`WRK-040`)
- **Seams:** `core/procedural.py`, `core/__init__.py`, `engine/runner.py`, `ui/server.py`, `ui/commands.py`, `ui/phrase_lab_draw.py`, `ui/gesso_app.py`

## 1. Goals

Give the focused Piano-Roll Motif Board (`ƒ Lab`) full expressive parity with (and beyond) the `ƒ Gen` modal without leaving the board:

1. **Interactive `✂ Cut` Tool (replacing fixed-midpoint `Split`)**:
   - Toolbar mode toggle: `Select` (default) vs `✂ Cut` (shortcut `C`, `Esc` returns to `Select`).
   - Hovering over any Motif Block in `✂ Cut` mode draws a live snapped vertical amber cut-line with a beat readout (`✂ b6.0`); clicking cuts that block at the exact beat into two independent blocks preserving their full `fx` stack.
2. **Universal Voicing & Octave Shaper (`voicing_shape_phrase`)**:
   - Works on **any** `phrase` (chords, melodies, arpeggios, basslines).
   - Groups near-simultaneous notes (`<= 0.05` beat) into vertical sonorities sorted low→high and applies:
     - `shape`: `keep | close | open | drop2 | drop3 | spread | inv1 | inv2 | inv_dn`
     - `octaves`: sequence of octave offsets (e.g. `[0]`, `[-1, 0]`, `[0, 1]`, `[-1, 0, 1]`, `[-1]`, `[1]`) duplicating/shifting notes across octaves
     - `bass_oct`: `0 | -1 | -2` (doubles lowest note of each sonority down 1–2 octaves)
     - `top_oct`: `0 | 1` (doubles highest note of each sonority up 1 octave)
   - Available both as standalone DAG verb `phrase.voicing` and as a stackable block FX module `voicing`.
3. **Ordered Stackable Block Transform Rack (`block["fx"]`)**:
   - Each Motif Block accepts an ordered list `fx: [{id, kind, enabled, params}]` evaluated top-to-bottom after trim/slice.
   - Supported module kinds (full `ƒ Gen` + motif algebra parity):
     - `voicing`: `{shape, octaves, bass_oct, top_oct}`
     - `arp`: `{pattern, rate, octaves, gate, seed}`
     - `rhythm`: `{phrase_id, mode}` (`chord | arp_up | arp_down | bass | bass_oct`) — tracked in `origin.inputs["phrases"]` with DAG cycle enforcement
     - `harmonize`: `{degree, include_source}`
     - `invert`: `{diatonic}`
     - `retrograde`: `{}`
     - `time_scale`: `{factor}`
     - `repeat`: `{times}`
     - `humanize`: `{timing, vel, seed}`
     - `transpose`: `{semitones, diatonic}`
   - Legacy flat block fields (`invert`, `retrograde`, `time_scale`, `arp_pattern`, `harm_degree`) remain 100% supported for backward compatibility.
4. **Right `ƒ Lab` Inspector (`w = 242 px`) with 3 Live Tabs**:
   - **`ƒ FX` (Block Stack)**: add, bypass (`●`/`○`), reorder (`↑`/`↓`), tweak parameters, and delete stacked transforms on the selected block.
   - **`♫ Chd` (Chords Editor)**: edit progression string, bars, octave, voicing, gate; either **`✦ Create + Drop`** (new `phrase.chords` dropped onto board) or **`↻ Update Src`** (live in-place edit if the selected block's source is a `phrase.chords` node).
   - **`◎ Euc` (Euclidean Editor)**: edit `k`, `n`, `rot`, `step`, `bars`, `pitch` with live visual step pattern (`● ○ ● ● ○ ● ○ ●`); either **`✦ Create + Drop`**, **`⚡ Apply to Blk`** (attaches a `rhythm` FX module onto the selected block!), or **`↻ Update Src`** (live in-place edit if the selected block's source is a `phrase.euclidean` node).

## 2. Worked Examples (POS & NEG)

### POS-01 — Universal Voicing & Octave Shaper on Chords and Melodies
- Input: C major triad `[60, 64, 67]` at beat `0`.
  - `voicing_shape_phrase(src, shape="open")` → `[60, 67, 76]` (2nd voice `E4` raised `+12` to `E5`).
  - `voicing_shape_phrase(src, shape="drop2")` → `[52, 60, 67]` (2nd-highest `E4` dropped `-12` to `E3`).
  - `voicing_shape_phrase(src, shape="inv1")` → `[64, 67, 72]` (`C4` rotated up `+12` to `C5`).
  - `voicing_shape_phrase(src, shape="keep", octaves=(-1, 0), top_oct=1)` → `[48, 52, 55, 60, 64, 67, 79]` (full lower octave + top melody note doubled `+1` octave).
- Input: Single-note melody `[60, 62, 64]`.
  - `voicing_shape_phrase(src, shape="open", octaves=(0, 1))` → `[60, 72, 62, 74, 64, 76]` (single notes stay intact and double cleanly 1 octave up!).

### POS-02 — Order-Sensitive Stackable FX Pipeline (`voicing -> arp -> harmonize`)
- Block has `fx = [voicing(open, octaves=(0,)), arp(up, rate=0.5, octaves=1), harmonize(degree=3, include_source=True)]`.
- Order matters: `voicing` opens the chord BEFORE `arp` walks the widened pitches, and `harmonize` then layers diatonic 3rds on each arpeggiated note. Moving `arp` above `voicing` changes the result deterministically (`lab.fx_move`).

### POS-03 — Interactive `✂ Cut` at Exact Beat + Preserved FX Stack
- A 16-beat block at beat `0` with `fx=[arp(up)]` is cut at beat `6.0` (`lab.split_block <bd> block_id=b1 beat=6`).
- Result: `b1` covers `[0, 6)` and `b2` covers `[6, 16)`, BOTH inheriting the `fx=[arp(up)]` stack independently.

### NEG-01 — Cycle Guard for `rhythm` FX Module
- Calling `lab.fx_add <board_id> block_id=b1 kind=rhythm phrase_id=<board_id>` attempts to depend on `<board_id>` itself.
- `StudioRunner.update_procedural_phrase()` syncs all `fx[kind=="rhythm"].params["phrase_id"]` into `origin.inputs["phrases"]` and raises `CycleError`; the board remains unmutated.

### NEG-02 — Out-of-Bounds Cut Beat Rejected Cleanly
- Calling `lab.split_block <board_id> block_id=b1 beat=0` (at or outside block bounds) fails cleanly with `ValueError` without mutating the board.
