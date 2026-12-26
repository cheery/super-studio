# SPEC-054: Live MIDI CC-Learn, Mod Wheel (CC1), Pitch Bend & Automation Curve Recording (`WRK-057`)

- **Status:** Verified (shipped 2026-12-24)
- **Work Card:** `WRK-057`
- **Owner:** Super Studio Core / Engine / Gesso UI
- **Invariants:** `G06-core-boundary` (pure stdlib `core/midi_cc.py`), zero `v1` golden-fixture drift, atomic Undo/Redo on all canonical `curve`/node writes, non-overlapping `TM-1` track automations, uniform `layer=10` Gesso modal hit regions (`BUG-064`).

---

## 1. Problem & Goal

`WRK-029` / `SPEC-049` wired live ALSA Sequencer MIDI `note_on`, `note_off`, and `CC 64` (Sustain Pedal), yet physical hardware MIDI controllers — rotary knobs, faders, Mod Wheel (`CC 1`), Volume (`CC 7`), Pan (`CC 10`), Expression (`CC 11`), Channel Aftertouch, and Pitch Bend (`-8192..8191`) — had no live effect on WASM synth/FX knobs, Mixer controls, or Track automation curves.

This spec defines:
1. **Zero-setup musical CC defaults:** Sustain (`CC 64` live preview hold), Mod Wheel (`CC 1` → active WASM cartridge primary expressive knob when unbound), Volume/Expression (`CC 7` / `CC 11` → live preview/channel gain), Pan (`CC 10` → live preview/channel pan), and Pitch Bend (`±2` semitones live audition pitch shift when unbound).
2. **Interactive & CLI MIDI Learn:** Binding any MIDI CC (`0..127`), Pitch Bend (`pb`), or Aftertouch (`at`) to any `voice_knob` (WASM synth knob), `fx_param` (Mixer FX Rack module param / WASM FX knob), `mixer_gain`, `mixer_pan`, or `mixer_master_gain`, persisted cleanly per project in `<project_dir>/midi_bindings.json` (fail-safe on missing/corrupt JSON, zero `studio.json` schema changes).
3. **Simplified Canonical `curve` Automation Recording:** Recording live hardware CC / Pitch Bend movements during playback into simplified Ramer-Douglas-Peucker `curve` nodes spliced cleanly (non-overlapping `TM-1`) onto the active editable `track.automations` in 1 atomic Undo step — never bloating `studio.json` with hundreds of redundant raw CC events.

---

## 2. Pure Core Contract (`core/midi_cc.py`, Pure Stdlib — `G06` Clean)

### 2.1 Normalized MIDI Values & Parameter Mapping
- `normalize_midi_value(kind: str, raw_value: int) -> float`:
  - `"cc"` / `"aftertouch"`: clamps `raw_value` to `[0, 127]`, returns `raw / 127.0 ∈ [0.0, 1.0]`.
  - `"pitch_bend"`: clamps `raw_value` to `[-8192, 8191]`, returns `(raw + 8192) / 16383.0 ∈ [0.0, 1.0]` (exact center `0 -> 0.5`).
- `map_midi_to_param(norm: float, min_val: float, max_val: float, *, step: float = 0.0, invert: bool = False) -> float`:
  - Applies `1.0 - norm` if `invert`, maps linearly to `[min_val, max_val]`, quantizes to `step` when `step > 0`, and clamps back into `[min_val, max_val]`.
- `MidiCCBinding`:
  - Immutable dataclass: `binding_id`, `source_kind` (`"cc" | "pitch_bend" | "aftertouch"`), `cc` (`0..127`, `-1` for `pitch_bend`, `-2` for `aftertouch`), `channel` (`-1` = Omni or `0..15`), `target_kind` (`"voice_knob" | "fx_param" | "mixer_gain" | "mixer_pan" | "mixer_master_gain"`), `node_id`, `param`, `min_val`, `max_val`, `step`, `invert`, `label`.
  - `matches_event(kind, cc, channel) -> bool`: matches source kind, exact `cc` (for `"cc"`), and `self.channel < 0 or self.channel == channel`.
  - `format_midi_source(source_kind, cc, channel) -> str`: e.g. `"CC1 Mod"`, `"CC74 Filter"`, `"Pitch Bend"`, `"Aftertouch"` (plus `chN` suffix when non-Omni).

### 2.2 Ramer-Douglas-Peucker Automation Curve Simplification
- `simplify_cc_points(raw_points: Sequence[tuple[float, float]], *, min_val: float, max_val: float, beat_eps: float = 0.0625, rel_tol: float = 0.015, max_points: int = 96) -> list[dict[str, Any]]`:
  - Sorts by beat, collapses samples within `beat_eps` keeping the latest value at that timestamp, converts beat offset relative to `start_beat = points[0][0]`, and runs iterative Ramer-Douglas-Peucker perpendicular error simplification scaled to `span = max(1e-6, max_val - min_val)` so linear ramps collapse to 2 endpoints while peaks/valleys are preserved within `rel_tol * span`.
  - Output points match `core/kinds.py::_normalize_curve`: `[{"beat": "0", "value": "...", "interp": "linear"}, ...]`, strictly `len <= max_points`, never empty.

### 2.3 Non-Overlapping Track Automation Splice (`TM-1` Safe)
- `splice_track_automation(automations: Sequence[Mapping[str, Any]], new_auto: Mapping[str, Any]) -> list[dict[str, Any]]`:
  - Removes or trims existing automation segments targeting the same `(channel, param)` that overlap `[new_start, new_start + new_dur)` so `core/kinds.py`'s strict non-overlapping `TM-1` validation NEVER raises when overdubbing hardware CC automation!

---

## 3. ALSA & Mock MIDI Input Extensions (`engine/midi_input.py`)

- Parse Linux ALSA Sequencer events:
  - `_SND_SEQ_EVENT_CHANPRESS = 12` → `MidiEvent(kind="aftertouch", channel=ch, cc=-2, value=clamp(val, 0, 127))`
  - `_SND_SEQ_EVENT_PITCHBEND = 13` → `MidiEvent(kind="pitch_bend", channel=ch, cc=-1, value=clamp(val, -8192, 8191))`
- Track `last_cc_event: MidiEvent | None` and `pitch_bend_raw: int` (`-8192..8191`) on `LiveMidiController` for live HUD & pitch-bend auditioning.
- Add `MidiCCRecordingSession` capturing per-target `(beat, mapped_value)` streams (plus target metadata: `channel_key`, `target_param`, `unit`, `min_val`, `max_val`, `label`) when CC automation recording is armed.

---

## 4. CommandBus Verbs (`ui/cmd/live_io.py`)

- `midi.pitch_bend <value> [channel=0] [beat=<float>]` — inject Pitch Bend (`-8192..8191`).
- `midi.learn <target_kind> <node_id> <param> [cc=<0..127|pb|at>] [channel=omni|0..15] [min=<f>] [max=<f>] [step=<f>] [invert=true|false] [label="..."]`
  - Without `cc=`, arms interactive Learn mode (next incoming CC / Pitch Bend / Aftertouch auto-binds & disarms).
  - With `cc=`, binds immediately and persists to `<project_dir>/midi_bindings.json`.
- `midi.learn_cancel` — disarms pending Learn mode.
- `midi.unlearn <binding_id|all>` — removes one or all bindings and persists.
- `midi.bindings` — lists all active bindings + armed learn status.
- `midi.cc_rec_start [track=<id>]` / `midi.cc_rec_stop` — records hardware CC/Pitch-Bend automation into simplified canonical `curve` nodes on the active editable Track (atomic 1-step Undo commit).

---

## 5. Gesso UI Surfaces (`ui/gesso/{midi_mic,editors_extra,handlers_input}.py`)

1. **Voice Editor WASM Knobs (`editors_extra.py`):** Compact `CC` pill button (`btn_wasm_learn_0..7`) beside each WASM synth knob showing active binding (`CC1` / `PB` in blue, pulsing amber `◎…` when armed for MIDI Learn, or muted `CC` when unbound; clicking a muted `CC` pill arms MIDI Learn, clicking an amber `◎…` pill cancels Learn, and clicking a blue bound pill unlearns that knob's CC binding).
2. **Mixer FX Rack Parameter Bars (`handlers_input.py`):** Right-clicking any `fx_bar:<mi>:<pi>` opens a crisp context action or directly arms MIDI Learn for that exact FX parameter (`fx_chain_id`, `mi:param_key`, exact `[lo, hi, step]` range) and shows a toast `◎ Twist a MIDI knob/wheel to bind...`.
3. **`▦ MIDI` Modal (`ui/gesso/midi_mic.py`, uniform `layer=10`):**
   - Live readout of last MIDI CC / Pitch Bend event (`Last CC: CC1 Mod = 96 · PB: +0.00`).
   - Armed MIDI Learn status bar (`◎ Learning: Acid 303 · Cutoff — twist any hardware knob! [Cancel]`).
   - Compact **CC Bindings** list (up to 4 visible rows + count, per-row `×` unlearn button, `Clear` button) + **`● Rec CC → Curve`** button for recording live hardware sweeps directly onto the active Track.
   - Quick **`+ Learn Ch Gain`** / **`+ Learn Ch Pan`** / **`+ Learn Master`** buttons right inside the modal for instant 1-click fader/pan binding even without leaving the modal!

---

## 6. Worked Examples (`POS` / `NEG`)

- **POS-01 (Interactive MIDI Learn → WASM Knob):** User runs `midi.learn voice_knob v_acid knob.cutoff` (arms Learn), then sends `midi.cc 74 100`. Learn auto-binds `CC 74 -> v_acid/knob.cutoff`, disarms, persists to `midi_bindings.json`, and sets `v_acid` `cutoff` to `round(100/127, 2) == 0.79`. Subsequent `midi.cc 74 32` immediately updates `cutoff` to `0.25`.
- **POS-02 (Zero-Setup Mod Wheel CC1 & Pitch Bend):** With no bindings configured, sending `midi.cc 1 127` while a `wasm_synth` voice with a `cutoff` knob is active smoothly moves `cutoff` to `max_val`! Sending `midi.pitch_bend 8191` followed by `midi.note_on 60 vel=100` shifts live audition pitch by `+2.0` semitones (`62.0`) and resets cleanly on `midi.pitch_bend 0`.
- **POS-03 (Live Mixer Fader / Pan + Curve Automation Recording):** User binds `CC 7` to `ch_piano` `gain_db` (`[-24, +6]`), runs `midi.cc_rec_start`, sweeps 60 dense CC events across beats `0.0 .. 8.0` (`-18 dB → +2 dB → -6 dB`), and runs `midi.cc_rec_stop`. A single canonical `curve` node (`<= 12` simplified points, preserving endpoints & peak within `0.5 dB`) is created and spliced onto `track.automations` in 1 Undo step (`undo` removes both the automation and curve cleanly!).
- **POS-04 (FX Param Binding & Persistence Across Project Reload):** Right-clicking `fx_bar:0:0` on a Mixer `fx_chain` containing `gestate_tape_memory_v1` arms MIDI Learn for `fx_param` `0:knob.wet`; sending `midi.cc 1 96` binds and sets `wet = 0.75`. Reopening `GessoStudioApp(project_dir)` reloads the binding automatically from `midi_bindings.json`.
- **NEG-01 (Derived Track Guard & Corrupt Bindings File):** Calling `midi.cc_rec_start` targeting a derived (immutable) `track` fails closed with `ValueError` without mutating the graph. A truncated/corrupt `midi_bindings.json` loads gracefully as `[]` without crashing startup.
- **NEG-02 (TM-1 Overlap Protection):** Recording a second CC automation sweep overlapping `[2.0, 6.0)` on the same `(channel, param)` splices/trims the prior segment so `ProvenanceGraph` validation succeeds cleanly with zero `TM-1` overlap errors.
- **NEG-03 (Gesso Modal `layer=10` Invariant):** Every widget and hit region inside `_render_midi_modal` stays strictly at `layer=10` (`BUG-064`), and zero `v1` golden fixtures drift.
