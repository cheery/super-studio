# Spec 007: Decoupled Track-Against-Mixer Rendering, Nested Tracks & Non-Overlapping Automation Curves
- **Status:** approved (`WRK-010`)

## Problem & Scope

Stress-testing `/tmp/super-studio-demo2` revealed that tying `Track`s and `MixChannel`s together via manual "Bounce Track → go to Mixer → pick realization from dropdown" created duplicate parallel lists and friction.

**Solution:** Decouple **Time/Arrangement (`Track`)** completely from **Sound-Design/Stage (`Mixer`)** and combine them via **`render(Track, Mixer) → AudioClip`**:
- **`Track` (Multi-lane Arrangement):** Arbitrary number of visual lanes (lane position is purely visual organization, never dictating DSP). Holds:
  - placed **`AudioClip`s** (`realization`) OR **nested `Track`s** (reusable multi-stem sections like `"Chorus"`!), each routed to a logical Mixer channel key (`channel`, e.g. `"piano"`, `"lead_vocal"`);
  - placed **`AutomationCurve`s** (`curve` nodes) targeting `(channel, param)` (e.g. `("lead_vocal", "gain_db")`), strictly validated so two curves on the same Track NEVER overlap on the same `(channel, param)` (`OverlappingAutomationError`).
- **`Mixer` (`MixBoard` Stage):** Pure mixing desk defining named channels (`channel_key`), Volume/Pan/Sends/FX/Sidechains/Submixes — storing **zero clips**.
- **`render_track_against_mixer(track, mixer) → AudioClip` (`command="arrangement.render"`):**
  - Recursively flattens nested Tracks preserving each stem's channel routing, routes audio & automation curves into matching Mixer channels, passes unmapped channels cleanly through to Master at `0 dB` (emitting a warning so the Mixer UI offers 1-click `+ Add "<channel>" strip`), and outputs an immutable `AudioClip` with `lead_in_sec` & `tail_sec`.

## Contracts & Invariants

- **TM-1 (Strict Single-Track Automation Overlap Prevention):** Two automation entries on the same `track` targeting the same `(channel, param)` whose beat intervals `[start, start + duration)` intersect MUST raise `OverlappingAutomationError` (subclass of `PayloadValidationError`). Touching boundaries (`[0, 4)` and `[4, 8)`) are valid and do NOT overlap.
- **TM-2 (Nested Track Acyclicity & Stem Preservation):** Placing `Track B` inside `Track A` is valid and preserves `Track B`'s per-clip `channel` routing (unless overridden by the outer placement). Circular Track nesting (`A -> B -> A`) raises `CycleError`. If an outer Track places an automation curve overlapping a nested inner Track's curve on the same `(channel, param)`, the outer Track's curve takes deterministic precedence.
- **TM-3 (Unmapped Channel Safe Passthrough):** If a `Track` routes clips to a `channel` not present on the `Mixer`, `render_track_against_mixer()` passes those clips through to Master at `0 dB` and returns a clear warning naming the unmapped channel(s).
- **TM-4 (Idempotent & Transitive Provenance):** `render_track_against_mixer()` is pre-render idempotent (`cache_hit == True` on repeat call) and automatically becomes `STALE` whenever any upstream `Phrase`, `Voice`, `AudioClip`, nested `Track`, `curve`, `Decimal` param, `fx_chain`, or `MixBoard` changes — and refreshes cleanly via `recompute_all_stale()`!
- **TM-5 (Zero `core/` Coupling Violation):** `core/` remains 100% pure stdlib (`G06-core-boundary` green).

## Worked Examples (Graduate Directly into `tests/test_track_against_mixer.py`)

- **POS-01 (Nested Multi-Stem Section `"Chorus"` Rendered Against Two Different Mixers):**
  Create `"Chorus"` `track` containing Piano (`channel="piano"`) and Vocal (`channel="lead_vocal"`). Place `"Chorus"` at Beat 0 and Beat 8 inside `"Full Song"` `track`. Render `"Full Song"` against `"Dry Stage"` (`mix_board`) AND against `"Wet Room Stage"` (`mix_board` with Room Send) -> produces two distinct immutable `AudioClip`s (`Wet Room Stage` has reverb `tail_sec >= 1.2s`, `Dry Stage` has `tail_sec == 0`) with zero re-gluing of clips!
- **POS-02 (Automation Curve Fade-Out + Touching Boundaries + Transitive Stale):**
  Create a `"Fade Out"` `curve` (`[(0, 0), (4, -24)]`) targeting `("piano", "gain_db")` on `[0, 4)` and a second curve on `[4, 8)` (touching boundary allowed!). Render against Mixer -> second half of `[0, 4)` is measurably quieter than the start. Edit the `curve` node -> rendered arrangement immediately flips `STALE` -> `recompute_all_stale()` refreshes it!
- **POS-03 (Unmapped Channel Safe Passthrough Warning):**
  Route a clip to `channel="violin"` on a Track rendered against a Mixer having only `"piano"` -> succeeds with audible violin energy AND returns `"violin"` in `warnings` / `unmapped_channels`.
- **NEG-01 (Overlapping Automation Curves Rejected):**
  Adding two automation entries targeting `("lead_vocal", "gain_db")` on `[0, 6)` and `[4, 8)` on the same `track` raises `OverlappingAutomationError`.
- **NEG-02 (Nested Track Cycle Rejected):**
  Placing `Track A` inside `Track B` when `Track B` is already inside `Track A` raises `CycleError`.

## Blind Spots

- Unit tests verify exact sample-level automation gain envelopes, nested stem routing, reverb tails, and overlap rejection; subjective ergonomics of lane-vs-channel visual clarity require live browser composing feedback.
