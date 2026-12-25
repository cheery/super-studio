# SPEC-068 — Elektron-Style Step Sequencer (Per-Step WASM P-Locks, Hit Probability & Polymetric Lanes)

> Status: **Active** (`WRK-072`)
> Seam: `core/kinds.py`, `core/step_seq.py`, `engine/runner.py`, `engine/runner_mix.py`, `ui/cmd/step_elektron.py`, `ui/gesso/step_elektron.py`, `ui/gesso/phrase_score.py`, `ui/gesso/audio.py`, `ui/gesso/handlers_input.py`

## 1. Problem & Goal

Super Studio already ships a canonical Step Sequencer (`Steps` tab) and sample-accurate 64-frame WASM synth `knob_curves` (`WRK-062`), yet step patterns remain static across loops — missing Elektron-style per-step parameter locks (`p_locks`, e.g. Acid 303 cutoff/resonance spikes or Choir vowel shifts on single steps), probabilistic ghost hits (`prob`), and independent polymetric lane lengths (`lane_lengths`, e.g. `5/16` hi-hat over `4/4` kick/snare).

`SPEC-068` adds all three cleanly on top of canonical `phrase` nodes with zero `v1` golden-fixture hash drift.

## 2. Canonical Schema & Pure Evaluation

### 2.1 Optional Canonical Fields (`core/kinds.py`, Zero `v1` Hash Drift)
- On `phrase.notes[i]`:
  - `prob`: optional finite float in `(0.0, 1.0]` (canonicalized to 4 decimals; **omitted when `>= 1.0` or `None`**).
  - `p_locks`: optional dict `{knob_id: float}` (sorted keys, finite floats; **omitted when empty**).
- On `phrase`:
  - `lane_lengths`: optional dict `{str(pitch): int_steps}` where `pitch ∈ 0..127` and `steps ∈ 1..64` (16th-note `0.25`-beat steps; **omitted when empty**).

### 2.2 Pure Deterministic Evaluation (`core/step_seq.py`, `G06` Clean)
- `has_elektron_features(phrase_payload) -> bool`: fast O(N) check returning `False` for ordinary phrases (zero overhead).
- `evaluate_step_sequencer_phrase(phrase_payload, *, seed=42, base_knobs=None, lead_in_beats=0.0) -> tuple[list[dict], dict[str, list[tuple[float, float, list[dict]]]]]`:
  1. **Polymetric Expansion**: For each pitch `p` in `lane_lengths` with length `L` steps (`loop_beats = L * 0.25`), tiles all pattern notes of pitch `p` from `[0, loop_beats)` across `[0, core_beats)` cleanly, preserving `dur_beats`, `velocity`, `prob`, `p_locks`, and `shells`.
  2. **Deterministic Seeded Probability**: For each expanded note with `prob < 1.0`, hashes `sha256(f"{seed}:{pitch}:{start_beat:.4f}:{idx}")` uniformly into `[0.0, 1.0)` and triggers the note iff `u < prob`. Same `(phrase, seed)` is 100% deterministic; different seeds produce varied fills/ghost hits.
  3. **Per-Step P-Lock → Step `knob_curves`**: For each knob ID `kid` present in fired notes' `p_locks`, builds a single `step`-interpolated curve (`(0.0, total_beats, points)`) over the phrase where every locked step jumps cleanly to its locked value for its duration and restores `base_knobs.get(kid)` on unlocked steps (falling back to first locked value or `0.5` if unspecified).
- `merge_knob_curves(base_curves, plock_curves)` merges `phrase.automations` with P-Lock curves cleanly.

## 3. CommandBus Verbs & Tactile Step Sequencer UI

- **CommandBus (`ui/cmd/step_elektron.py`)**:
  - `step.set_plock <phrase_id> pitch=<p> beat=<b> knob=<id> value=<f|clear>`
  - `step.set_prob <phrase_id> pitch=<p> beat=<b> prob=<0.05..1.0>`
  - `step.set_lane_len <phrase_id> pitch=<p> steps=<1..64|off>`
- **Gesso Step Sequencer UI (`ui/gesso/step_elektron.py`)**:
  - Per-row polymetric length pill (`16` default or highlighted amber `5s`/`7s`; click cycles `default → 5 → 7 → 12 → 16 → default`, right-click clears), plus subtle cyan repeat indicators for wrapped polymetric hits and dimming beyond `lane_len` on Bar 1.
  - Per-pad amber `P` badge when `p_locks` are set and compact `%` label when `prob < 1.0`.
  - Compact bottom **Step Lock Bar** showing selected step (`Shift+Click` or last clicked pad), `Prob` cycle button (`100% / 75% / 50% / 25%`), and when a WASM Synth is chambered: `Knob` selector, value slider, and `× Clear` lock button.

## 4. Worked Examples (`POS` / `NEG`)

### `POS-01`: Per-Step Acid 303 Cutoff P-Locks Audibly Brighten Locked Steps Only
- A 1-bar Acid 303 (`gestate_acid303_v1`) phrase with base `cutoff=0.22` and `step.set_plock` locking `cutoff=0.95` on beats `1.0` and `3.0`:
  - Offline render AND live melody preview both produce measurably higher spectral centroid / HF energy (`>= 2×`) on beats `1.0` & `3.0` while keeping beats `0.0` & `2.0` dark and muted.

### `POS-02`: Polymetric `5/16` Over `4/4` Expansion & Deterministic Seeded Probability
- Setting `step.set_lane_len <pid> pitch=42 steps=5` with a single hi-hat at `beat=0.0` on a 1-bar (`16`-step) phrase expands cleanly to beats `[0.0, 1.25, 2.5, 3.75]`.
- Setting `prob=0.5` on 16 ghost steps fires ~4–12 hits deterministically for `seed=42` (identical on replay) and a different subset for `seed=99`.

### `POS-03`: Zero `v1` Golden-Fixture Drift & Tactile Gesso Step UI
- Existing `v1` golden fixtures retain identical `content_hash`.
- Clearing `prob=1.0`, `p_locks` (`value=clear`), or `lane_len=off` strips those optional keys completely.
- Headless Gesso `Steps` view renders polymetric pills, `P`/`%` pad badges, and the bottom Step Lock Bar cleanly with zero overlap/tofu.

### `NEG-01`: Fail-Closed Validation
- `prob <= 0` or `prob > 1` fails closed (`PayloadValidationError`).
- `lane_lengths` with `steps=0` or `steps=99` fails closed.
- `step.set_plock` on an empty step with no note fails closed cleanly.
