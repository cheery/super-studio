# Spec 022: Interactive Step Sequencer View over Canonical `phrase` Notes (`WRK-015`)

**Status:** Verified (shipped)

> **Status:** Spec ready (`2026-12-21`).
> **Goal:** Add an interactive, tactile 16-step **Step Sequencer** view mode (`Piano | Steps`) directly inside Super Studio's Gesso Phrase Editor (`ui/gesso_app.py`), operating on the **exact same canonical `phrase.payload["notes"]`** with full Undo/Redo, supporting both **GM Drum Kit** lanes (paired natively with `gestate_drums_v1`) and **`#project.key` Diatonic Scale** lanes for melodic patterns.

---

## 1. Design Principles

1. **Single Canonical Data Model (Zero Parallel Pattern Format):**
   Every step cell reads and mutates the exact canonical `phrase.payload["notes"]` list via typed `CommandBus` verbs (`step.toggle`, `step.clear_row`). Switching between `Piano` and `Steps` never copies, loses, or re-encodes notes, and every click participates in full DAG Undo/Redo and stale propagation (`INV-3`).
2. **Expressive Velocity Cycling (Accent / Normal / Ghost):**
   Real drum grooves live on dynamics. Left-clicking a step cycles cleanly:
   - Empty → **Normal** (`vel=104`, or `114` on downbeat steps `0, 4, 8, 12`)
   - Normal (`80..115`) → **Accent** (`vel=125`)
   - Accent (`> 115`) → **Ghost** (`vel=56`)
   - Ghost (`< 80`) → **Off** (deletes the note)
   Right-clicking any active step erases it immediately (`cycle=false`).
3. **Dual Lane Presets (`Kit` | `Scale`):**
   - **GM Drum Kit (`kit`):** 8 canonical drum rows matching `gestate_drums_v1` (top → bottom):
     `49 Crash`, `46 Open Hat`, `42 Closed Hat`, `45 Mid Tom`, `39 Clap`, `37 Rim`, `38 Snare`, `36 Kick`.
     (If the chambered Voice is a WASM cartridge declaring a `drum_map`, lane labels automatically reflect its kit map!)
   - **Diatonic Scale (`scale`):** 8 ascending notes of `#project.key` (using `core.procedural.parse_key_signature`), shifted by an editable `octave` (`2..6`, default `4`), rendered top-down so higher pitches sit above lower pitches just like the Piano Roll.
   - Auto-selects `kit` when the chambered Voice has a `drum_map` or the phrase's existing notes are predominantly in GM drum range (`35..54`), otherwise `scale` — and always manually switchable via `Kit | Scale`.
4. **Live Playhead Sync:**
   During `Space` playback in `Steps` view, `_build_transport_overlay` highlights the currently sounding step column in translucent cyan (`#38BDF8`), scoped strictly to `focal.kind == "phrase"` (`BUG-026`).

---

## 2. CommandBus Contract (`ui/commands.py`)

### `step.toggle <phrase_id> pitch=<int> beat=<float> [dur=<float>] [vel=<int>] [cycle=true|false]`
- Resolves `<phrase_id>`; rejects immutable derived phrases with `ImmutableNodeError` (must `Thaw` first).
- Searches `notes` for an existing note matching `int(n["pitch"]) == pitch` and `abs(float(n["start_beat"]) - beat) < 0.04`.
- If found:
  - If `cycle=false`: deletes the note.
  - If `cycle=true` (default): cycles velocity `Normal (80..115) -> Accent (125) -> Ghost (56) -> Off (delete)`.
- If not found:
  - Inserts `{"start_beat": Decimal(beat), "dur_beats": Decimal(dur), "pitch": pitch, "velocity": vel}` (default `dur=0.25`, `vel=104`).
- Persists atomically via `StudioApp.update_node`, returning canonical 1-line command and updated note count.

### `step.clear_row <phrase_id> pitch=<int> [bar=<int>]`
- Removes all notes with `int(n["pitch"]) == pitch` (restricted to `[bar*4, (bar+1)*4)` when `bar` is given, or entire phrase if omitted).
- Rejects immutable derived phrases cleanly.

---

## 3. Worked Examples (POS & NEG)

### Example 1 (POS): Building a 4/4 Drum Groove & Switching Back to Piano Roll
- Phrase `p_drums` (`length_bars = 1`, editable).
- Execute `step.toggle p_drums pitch=36 beat=0` → inserts Kick at beat `0.0` (`vel=104`).
- Execute `step.toggle p_drums pitch=36 beat=0 cycle=true` → upgrades Kick to **Accent** (`vel=125`).
- Execute `step.toggle p_drums pitch=36 beat=0 cycle=true` → drops Kick to **Ghost** (`vel=56`).
- Execute `step.toggle p_drums pitch=36 beat=0 cycle=true` → removes Kick (`len(notes) == 0`).
- Execute `step.toggle p_drums pitch=38 beat=1 vel=108` + `step.toggle p_drums pitch=42 beat=0.5 vel=85` → switching to `Piano` view shows the exact same 2 notes at MIDI `38` & `42`; `undo` cleanly reverts the last toggle!

### Example 2 (NEG): Derived Phrase Guard & Out-of-Range Pitch
- Phrase `p_arp` is a derived `phrase.arpeggiate` node (`is_editable == False`).
- Executing `step.toggle p_arp pitch=36 beat=0` raises `ImmutableNodeError` — zero mutation to the graph; user must `Thaw` first.
- Executing `step.toggle p_drums pitch=200 beat=0` raises `ValueError` (MIDI pitch must be in `0..127`).

---

## 4. Verification Plan

1. `tests/test_step_sequencer.py`:
   - Tests `step.toggle` full Normal → Accent → Ghost → Off cycle, `cycle=false` right-click erase, `step.clear_row` (bar-scoped and full), Undo/Redo round-trip, and NEG immutable-phrase + out-of-range pitch rejections.
   - Gesso `HeadlessSession` UI test: switches Phrase Editor to `Steps` mode, clicks cells in both `Kit` and `Scale` modes, verifies canonical notes appear identically when switching back to `Piano` mode, renders golden PNGs (`step_sequencer_kit.png`, `step_sequencer_scale.png`), and visually inspects them for zero overlap/clipping.
2. Full `pytest -q tests` + `tools/gate.py` 7/7 green.
