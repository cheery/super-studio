# Spec 043: Composer Flow Ergonomics — Take Voice Switch, Track Bar Shift, WASM Presets & `ƒ Lab` Punch/Overlay FX

**Status:** Verified (shipped) (`WRK-056`)

## Problem & Scope

Real songwriting in `/home/henri/super-studio-projects/ravit_teknomaailmaan/` surfaced four concrete workflow bottlenecks in `#project.notes`:

1. **Swapping an instrument on an existing Take (`take.set_voice`):** Changing a Take's `voice` (e.g., Piano → Techno Polysaw) previously required rendering a brand-new Take and manually replacing every clip across Tracks.
2. **Inserting/shifting bars on a Track (`track.insert_bars`):** Adding a forgotten 4-bar intro or inserting a breakdown mid-arrangement forced manually multi-selecting and dragging clips, automations, section markers, and meter changes separately.
3. **WASM Cartridge reference presets (`presets[]`):** All 10 WASM Synth and 4 WASM FX cartridges exposed raw numeric sliders without curated starting sounds.
4. **Procedural motif punch/overlay in `ƒ Lab` (`punch` FX):** Replacing or layering a recurring beat window (e.g. beat 1–2 of every bar with a power-pop turnaround) forced clicking `Thaw` and losing the live DAG link to `Rhythm` and `Chords`.

**Explicit Non-Goals:**
- Do NOT introduce general-purpose recursive DAG function nodes (`subgraph_fn`) yet — these four targeted primitives solve the real pain without adding schema complexity to `core/graph.py`.
- Do NOT break backward compatibility with existing `studio.json` `v1` files or older `cartridge.json` manifests lacking `"presets"`.

---

## Invariants & Worked Examples

### 1. In-Place Take Voice Switch (`ProvenanceGraph.rewire_derivation_input` + `take.set_voice`)
- **Invariant 1.1:** `ProvenanceGraph.rewire_derivation_input(node_id, input_key, new_input_ids, *, new_command=None, new_params=None)` enforces acyclicity, updates `origin.inputs[input_key]`, refreshes auto-generated node names when untouched by the user, clears `invocation_hash` so `is_stale(node_id)` turns `True`, and records 1 atomic Undo/Redo step.
- **Invariant 1.2:** `take.set_voice <take_id> <new_voice_id> [async=true|false]` rewires `inputs["voice"]`, updates `origin.command` to `audio.render.<new_engine>` (preserving explicit `guide_synth` sketch takes unless switching engines), preserves every Track clip reference, and triggers recomputation in-place.
- **POS-01:** Track `track_song` places `real_1` (`Grand Piano (Melody)`). Running `take.set_voice real_1 voice_wasm async=false` rewires `real_1.origin.inputs["voice"] == ("voice_wasm",)`, updates `real_1.origin.command == "audio.render.wasm_synth"`, updates `audio_sha256`, and leaves `track_song.payload["clips"][0]["source_node_id"] == "real_1"` intact. Undoing restores the prior voice and hash cleanly.
- **NEG-01:** Running `take.set_voice phrase_piano voice_wasm` (target is not a `realization`) or `take.set_voice real_1 phrase_piano` (target voice is not a `voice`) raises `ValueError` without mutating the graph.

### 2. Track Bar Insert / Shift (`shift_track_payload_bars` + `track.insert_bars`)
- **Invariant 2.1:** Pure stdlib `shift_track_payload_bars(payload, *, at_bar: int, delta_bars: int)` in `core/arrange.py` (`G06` clean) computes exact `at_beat` and `delta_beats` via `compute_track_bar_grid()`, shifting clips (`start_beat >= at_beat`), automations (`start_beat >= at_beat`), markers (`beat >= at_beat`), and meter changes (`bar >= at_bar`), and updates `length_bars` in 1 atomic Undo step.
- **POS-02:** Track (8 bars, 4/4) has clips at beat `0` and beat `16`, an automation at beat `16`, a marker at beat `0`, and a `3/4` meter change at bar `5`. Calling `track.insert_bars track_song 4 at_bar=1` shifts clips to `16` and `32`, automation to `32`, marker to `16`, meter change to bar `9`, and grows `length_bars` to `12`.
- **NEG-02:** Calling `track.insert_bars track_song -8 at_bar=1` when a clip sits at beat `4` refuses (or raises `ValueError` if shifting earlier would push any shifted item below `at_beat` / beat `0`), never silently corrupting negative beats.

### 3. Curated Reference Presets on WASM Synth & FX Cartridges
- **Invariant 3.1:** `WasmCartridge` and `WasmFxCartridge` parse optional `presets: [{id, label, knobs, description?}]` from `cartridge.json`; manifests omitting `"presets"` load cleanly with `presets=()`.
- **Invariant 3.2:** `voice.update <voice_id> preset=<preset_id>` and `fx.set_param <fx_id> <idx> preset=<preset_id>` apply all preset knob values atomically in 1 Undo step; unknown preset IDs raise `ValueError`.
- **POS-03:** All 10 cartridges in `models/wasm/` and all 4 cartridges in `models/wasm_fx/` declare `>= 3` valid presets whose knob IDs and ranges match their declared `knobs`. Applying `voice.update voice_gamelan preset=gamelan` sets `voice.payload["default_params"]["knobs"]` to the preset's exact values.
- **NEG-03:** Applying `voice.update voice_gamelan preset=nonexistent_preset` raises `ValueError` without modifying knobs.

### 4. Procedural `Punch / Overlay` FX in `ƒ Lab` (`punch_overlay_phrase`)
- **Invariant 4.1:** Pure stdlib `punch_overlay_phrase(base_payload, overlay_payload, *, every_bars=1.0, at_beat=1.0, window_beats=1.0, mode="replace")` in `core/arrange.py` repeats `overlay_payload` every `every_bars` bars at local `at_beat` within `[slot_start, slot_start + window_beats)`. `mode="replace"` removes base notes whose `start_beat` falls in the window before inserting overlay notes; `mode="layer"` retains base notes.
- **Invariant 4.2:** `"punch"` is registered in `VALID_BLOCK_FX_KINDS`, synced into `phrase.arrange`'s cycle-checked `origin.inputs["phrases"]`, and live-cascades whenever the overlay phrase is edited.
- **POS-04:** 4-bar base phrase (constant `A4` gallop on `0, 0.5, 0.75, 1, 1.5, 1.75...`) + 1-beat overlay phrase (`C5@0, B4@0.5, C5@0.75`) with `every_bars=1, at_beat=1.0, window_beats=1.0, mode="replace"` replaces beats `1.0..2.0`, `5.0..6.0`, `9.0..10.0`, `13.0..14.0` with `C5-B4-C5` while keeping beats `0..1` and `2..4` untouched — recreating *Ravit teknomaailmaan*'s `Melody (Powerful)` 100% procedurally!
- **NEG-04:** Adding a `punch` FX whose `phrase_id` points back to the enclosing `phrase.arrange` board raises `CycleError` and leaves the DAG unchanged.

---

## Blind Spots

- Automated unit tests verify math, DAG rewiring, Undo/Redo, and preset schema validity, but **cannot judge musical taste of WASM presets** or **visual layout legibility of new dropdowns/buttons** — requires headless Vulkan PNG visual inspection of all four UI controls and ear-checking preset sounds.
