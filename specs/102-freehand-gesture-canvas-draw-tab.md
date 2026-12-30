# SPEC-102 · Freehand Gesture & UPIC Canvas (`∿ Draw` Tab in Phrase Editor)

- **Status:** Draft (`WRK-117`)
- **Owner:** Super Studio Core & Gesso UI
- **Related:** `SPEC-022` (Step Sequencer), `SPEC-032` (Sheet Music), `SPEC-055` (Per-Phrase Knob Automation), `SPEC-086` (Paint Brush), `SPEC-101` (Direct `ƒ Board`)

## 1. Problem & Goal

Super Studio's Phrase Editor currently provides three discrete grid-box views (`Piano`, `Steps`, `Sheet`). Because all three present quantized time×pitch rectangles, they exert an implicit compositional gravity toward symmetrical, motoric, grid-aligned music.

`SPEC-102` adds a fourth peer view — **`∿ Draw` (`view_mode = "draw"`)** — inspired by Iannis Xenakis's **UPIC** and Don Buchla's gesture controllers. Musicians draw freehand strokes on a gridless nocturnal canvas directly onto the canonical `phrase` node (`notes` + `automations`), enabling unquantized singing contours, stochastic clouds, sustained drone strata, and live sculpted WASM knob waves (`knob.cutoff`, `knob.morph`, etc.), while remaining 100% interoperable with `Piano`, `Steps`, `Sheet`, Track View, Undo/Redo, and offline/live audio rendering.

## 2. Canonical Data Model & Invariants

1. **Zero `v1` Hash Drift (`core/kinds.py`):**
   - `phrase.payload["view_mode"]` accepts `"piano" | "steps" | "score" | "draw"` (aliases `"sheet"` -> `"score"`, `"gesture"`/`"upic"` -> `"draw"`).
   - Default `"piano"` continues to be omitted on normalization.
2. **Headless Pure Core (`core/gesture_canvas.py`, `G06` clean):**
   - Zero `ui/`, `torch`, `numpy`, or `acestep` imports.
   - All coordinates are expressed in musical `beat` (continuous float/Decimal, NOT forced onto 16th-note grid!) and continuous MIDI `pitch_f` (`21.0 .. 108.0`).
   - All brush synthesizers are deterministic given `(points, params, seed)` and clamp outputs cleanly to `[min_beat, max_beat)` and MIDI `[21, 108]`, velocity `[1, 127]`.
3. **5 Brush Modes:**
   - `arc`: Smooth unquantized legato melodic contour along the drawn stroke. Slower gestures emit longer singing notes; faster sweeps emit fluid runs; velocity breathes organically with contour height & motion speed.
   - `cloud`: Deterministic PRNG stochastic cloud (`spread_st`, `density`, `seed`) scattering unquantized notes & varied durations around the drawn path (Xenakis / Eno textures).
   - `ribbon`: Sustained overlapping drone/chordal strata spanning the stroke duration (`harmony`: `unison`, `fifth`, `triad`, `cluster`), with optional gentle pitch-drift splits on long vertical sweeps.
   - `wave`: Continuous `[0.0, 1.0]` automation wave written directly to `phrase.payload["automations"]` as a canonical `curve` node targeting `param` (e.g. `knob.cutoff`, `knob.morph`), replacing/updating any existing phrase automation for that same `param` in 1 atomic Undo step.
   - `erase`: Spatial radius eraser removing notes whose center `(start_beat + 0.5*dur, pitch)` falls within `(beat_radius, pitch_radius)` of any stroke segment.
4. **Pitch Pull (`snap`):**
   - `free` (default — breaks diatonic gravity!): chromatic 12-TET nearest semitone.
   - `key`: snaps to active `#project.key` pitch classes (respecting `phrase.key_override`).
   - `mask`: snaps to active Phrase Mask chord/scale tones when set (falls back to `key` if no mask).
5. **Fail-Closed Immutability & 1-Step Undo:**
   - `phrase.gesture_draw` refuses derived/immutable phrases (`ValueError` with Thaw guidance).
   - Every committed stroke (notes or wave curve) records **strictly 1 Undo step**.

## 3. CommandBus Contract

```text
phrase.set_view_mode <phrase_id> <piano|steps|score|draw>
phrase.gesture_draw <phrase_id> brush=<arc|cloud|ribbon|wave|erase> pts=<b:p[:t],...>
                    [snap=free|key|mask] [vel=84] [density=0.5] [spread=5]
                    [harmony=fifth|unison|triad|cluster] [param=knob.cutoff]
                    [seed=1] [beat_r=0.4] [pitch_r=2.0]
```

## 4. Worked Examples (`POS` / `NEG`)

### `POS-01`: Unquantized `arc` stroke breaks 16th-note grid & breathes in velocity
- **Input:** `pts="0.13:60.2:0.0,1.47:67.4:0.45,3.21:64.1:0.95"`, `brush=arc`, `snap=free`, `vel=80`.
- **Expected:** Generates unquantized notes whose `start_beat` values include non-16th offsets (e.g. `0.13`), smooth legato durations covering the stroke, velocity breathing across `[62, 102]`, committed in 1 Undo step; `Undo` restores prior notes verbatim.

### `POS-02`: `cloud` stroke is deterministic per seed & respects `snap=key`
- **Input:** `pts="0.0:64.0,4.0:72.0"`, `brush=cloud`, `snap=key` (key=`D minor`), `spread=7`, `density=0.6`, `seed=17`.
- **Expected:** Emits multiple unquantized cloud notes all belonging to `D minor` pitch classes `{2,4,5,7,9,10,0}`, identical across repeated runs with `seed=17`, distinct when `seed=18`.

### `POS-03`: `ribbon` stroke creates sustained drone strata
- **Input:** `pts="0.5:48.0,6.5:48.2"`, `brush=ribbon`, `harmony=fifth`, `snap=free`.
- **Expected:** Emits two sustained overlapping notes (`C3=48` and `G3=55`) spanning `~6.0` beats (`start_beat ≈ 0.5`, `dur_beats ≈ 6.0`).

### `POS-04`: `wave` stroke sculpts live `phrase.automations` knob curve
- **Input:** `pts="0.0:36.0,4.0:84.0,8.0:48.0"`, `brush=wave`, `param=knob.cutoff`, `y_min=36`, `y_max=84`.
- **Expected:** Creates/updates a single `curve` node attached to `phrase.payload["automations"]` with `param="knob.cutoff"`, points monotonically rising `0.0 -> 1.0 -> 0.25`, committed in 1 atomic Undo step; re-drawing `knob.cutoff` updates that curve cleanly without leaking duplicate automation entries.

### `POS-05`: `erase` stroke removes only notes touched by stroke radius
- **Input:** Existing notes at `(1.0, 60)` and `(5.0, 72)`; `brush=erase`, `pts="0.9:60.2,1.3:59.8"`.
- **Expected:** Removes `(1.0, 60)` and preserves `(5.0, 72)` in 1 Undo step.

### `NEG-01`: Immutable derived phrase rejects `phrase.gesture_draw`
- **Input:** `phrase.gesture_draw <derived_arp_id> brush=arc pts="0:60,2:64"`.
- **Expected:** Fails closed (`ok=False`, error mentions derived/immutable & Thaw), graph untouched.

### `NEG-02`: Invalid brush or empty/malformed `pts` fails closed
- **Input:** `brush=laser` or `pts=""` or `pts="bad"`.
- **Expected:** Fails closed (`ok=False`) with clear usage error, zero partial state mutation.

## 5. Gesso UI Contract (`ui/gesso/gesture_draw.py`)

- `phrase_view_tabs` appends `("draw", "∿ Draw")` (available on all phrases alongside `Piano`, `Steps`, `Sheet`, and procedural direct tabs).
- Canvas uses zero tofu symbols (DejaVuSans-safe `∿`, `〜`, `☁` -> use crisp safe symbols `∿`, `~`, `◌`, `≡`, `×` — verify visually in headless PNGs at `1280×720` and `1024×720`!).
- Top strip inside the `∿ Draw` card hosts: Brush tabs (`~ Arc | ◌ Cloud | ≡ Ribbon | ∿ Wave`), Snap selector (`Free | Key | Mask`), context parameter (`Spread` / `Harmony` / `Target Knob`), `Vel −/+`, and `⌫ Erase` toggle (right-click drag always erases!).
- Scrollable/zoomable hit region passes `capture_wheel=True` (`T01`), renders live glowing stroke trail & automation wave overlay, live pitch audition while sweeping, and live animated playhead during playback.
