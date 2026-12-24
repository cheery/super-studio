# SPEC-057: Phrase-Local Automation Curves & Unified Phrase MIDI Note+CC Recording (`WRK-064`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-064`
- **Owner:** Super Studio Core / Engine / MIDI Input / Gesso UI
- **Invariants:** `G06-core-boundary` (pure stdlib `core/kinds.py` + `core/midi_cc.py`), zero `v1` golden-fixture hash drift (`automations` omitted when empty), atomic 1-step Undo on MIDI recording stop, `Trap T03` parity between Phrase live playback, `render.run` takes, and Track bounce.

---

## 1. Problem & Goal

In Super Studio, MIDI note recording (`midi.rec_start`) targets the active **`phrase`**, while MIDI CC recording (`midi.cc_rec_start`) previously targeted only a **`track`**. As a result, playing a musical riff with live Mod Wheel (`CC 1`) or filter cutoff knob sweeps in the Phrase Editor captured only the notes and left the Voice frozen at the final knob value.

This spec adds first-class optional **`phrase.automations`** backed by canonical `curve` nodes so expressive parameter sweeps live directly on the `phrase`, record simultaneously with MIDI notes in one pass, play live in the Phrase Editor, render automatically into `realization` takes, and travel with the phrase everywhere it is placed on a Track (with Track-level `voice:<id>` curves able to override on top).

---

## 2. Canonical Schema (`core/kinds.py`, `G06` Clean)

- Optional `phrase.automations`: list of dicts:
  ```json
  {
    "auto_id": "pauto_1",
    "curve_node_id": "node_curve_xyz",
    "param": "knob.cutoff",
    "start_beat": "0",
    "duration_beats": "16",
    "label": "cutoff"
  }
  ```
- **Hash Parity:** When `automations` is empty, `"automations"` is **omitted** from normalized `phrase` payloads (zero `v1` golden-fixture drift).
- **DAG Structural Refs:** `extract_structural_refs("phrase", ...)` and `rewrite_structural_refs("phrase", ...)` include every `auto["curve_node_id"]` so editing a `curve` node automatically marks dependent takes `STALE` and `project.bundle`/node rewrites stay consistent.
- **Pure Splice (`core/midi_cc.py`):** `splice_phrase_automation(existing, new_auto)` performs non-overlapping `TM-1` replacement per `param` (mirroring `splice_track_automation`).

---

## 3. Engine & Playback Contract

1. **`StudioRunner.collect_phrase_knob_curves(graph, phrase, *, lead_in_beats=0.0)` (`engine/runner.py`):**
   - Resolves all `phrase.automations` targeting `knob.<id>` into `(knob_curves_dict, curve_node_ids, sig_tuple)`, shifting `start_beat` by `+lead_in_beats` so front pickup tails stay aligned.
   - Wired into `render_realization()`, `_recompute_single_stale()`, and `snapshot_async_recompute()`: adds `curve_node_ids` to `origin.inputs["auto_curves"]` (when non-empty) and injects `params["knob_curves"]` for `wasm_synth` renders.
2. **Track Precedence (`engine/runner_mix.py::render_automated_wasm_clip_audio`):**
   - When re-synthesizing a WASM clip on a Track (due to Track knob curves OR `WRK-063` Tempo Map), starts from `phrase.automations` as base `knob_curves` and appends Track-level `voice:<id>` / `<channel>` curves on top (Track overrides Phrase where overlapping).
3. **Live Phrase Playback (`ui/gesso/audio.py::_sync_audio_for_melody`):**
   - Evaluates `collect_phrase_knob_curves()` into `_render_wasm_preview_pcm()` and includes curve content hashes in `_active_melody_live_sig()`, so pressing `Space` in Phrase Editor immediately plays the phrase's expressive WASM knob curves live.

---

## 4. Unified Phrase MIDI Recording & Commands

1. **Unified MIDI Note + CC Recording (`ui/gesso/midi_mic.py`):**
   - `midi.rec_start` arms BOTH note recording (`_midi_session`) AND companion phrase CC recording (`_midi_phrase_cc_session`) on the same beat clock.
   - During Phrase recording, any `voice_knob` binding OR zero-setup `CC 1` Mod Wheel on the active WASM Voice feeds `_midi_phrase_cc_session`.
   - `midi.rec_stop` commits recorded notes AND Ramer-Douglas-Peucker simplified `curve` nodes spliced into `phrase.automations` in **ONE atomic Undo step** (supporting both note+CC takes AND pure CC overdubs with 0 new notes!).
2. **CommandBus (`ui/cmd/phrase_voice_score.py`):**
   - `phrase.add_auto <phrase_id> param=knob.<id> [beat=0] [dur=<phrase_beats>] [from=0.1] [to=0.9]`
   - `phrase.remove_auto <phrase_id> <auto_id|param>`
3. **Phrase Editor UI (`ui/gesso/phrase_score.py`):**
   - Compact automation pills showing attached `phrase.automations` (click to open that `curve` in Curve Editor; `×` to detach; `+〰` quick-add for active WASM voice).

---

## 5. Worked Examples (`POS` / `NEG`)

- **POS-01 (Unified MIDI Note + Mod Wheel Recording into Phrase → Audible Render & Live Play):**
  Record 8 Acid 303 notes while sweeping `CC 1` Mod Wheel (`8 -> 124`) during one `midi.rec_start` / `midi.rec_stop` pass on a `phrase`:
  - `phrase.payload["notes"]` receives 8 notes AND `phrase.payload["automations"]` receives 1 canonical `curve` node (`param="knob.cutoff"`) in 1 Undo step (1 `history.undo` reverts both).
  - Rendering `render.run` AND live Phrase playback (`_sync_audio_for_melody`) both show dramatic Bar 1 → Bar 2 filter brightening (`> 5×` high-frequency ratio), and editing the `curve` node marks the take `STALE`.
- **POS-02 (Phrase Automation Travels to Track + Track Override Precedence):**
  Placing the phrase's take twice on a Track (Bar 1 and Bar 5) carries its phrase automation into both placements (even under a `WRK-063` Tempo Map!); adding a Track-level `voice:<id> knob.cutoff` curve over Bar 5 overrides Bar 5 while leaving Bar 1's phrase curve intact.
- **NEG-01 (Empty Automations Hash Parity & Invalid Param Rejection):**
  A phrase with no automations omits `"automations"` from its payload (100% bit-identical to `v1` golden fixtures); `phrase.add_auto` with missing/invalid `param` or non-phrase target fails cleanly with a descriptive error and leaves the graph untouched.
