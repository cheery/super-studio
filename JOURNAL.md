# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, enforced by `tools/gate.py`). Settled decisions (`DEC-NNN`) include `Why:`, `Rejected:`, and `Reversibility:`. Never duplicate `git log`.

## 2026-12-19 — Session 010: Fix `BUG-007`, `BUG-008`, `BUG-009` (Exact LoRA Training Prompt, Pure Stage Mixer & Live WebAudio Automation Playback)

### Decisions

- **DEC-014**: Unify Lens 3 (`Play (Space)`) and Topbar (`Play Mix`) onto a single live **`WebAudioMixer.playTrackAgainstMixer(trackNode, boardNode)`** engine that routes flattened Track clips (and nested Tracks) through live `channel_key` strips, Sends, FX, and `AudioParam.setValueCurveAtTime` automation curves, and completely remove legacy `"Direct source"` overrides from Mixer strips.
  - **Why:** Users expect to hear `gain_db`/`pan` automation curves and Mixer FX immediately on `Space` without waiting for an offline render, and leaving legacy `"Direct source"` dropdowns on Mixer strips caused silent playback failures and double-routing confusion.
  - **Rejected:** Keeping separate `TrackAudioPlayer` (raw clips, no automation) and `WebAudioMixer` (`source_node_id` only) engines (caused divergent sound between live preview and offline `Render Track × Mixer`).
  - **Reversibility:** High (backend `mix_channel.source_node_id` remains supported in `core/` and `engine/` for API callers while UI stays cleanly Track-against-Mixer).

### Kaizen

- **Learned:** Never launch a second local ACE-Step XPU diagnostic subprocess while the user's Super Studio server already holds the warm worker in 28 GB Intel Arc VRAM (`T06` applies across processes, not just threads!). Always inspect saved `studio.json` + code first. Also: LoRA conditioning strings like `SUPER_INSTRUMENT_INSTRUCTION` must be single-sourced and verified by a unit test so paraphrasing can never silently drift from training data.
- **Mistakes & mechanism:** Two paraphrased copies of `SUPER_INSTRUMENT_INSTRUCTION` drifted from `~/daw`'s exact training string (`BUG-007`), and `Direct source` + split WebAudio players broke live Track-against-Mixer playback (`BUG-008`/`BUG-009`) -> unified `SUPER_INSTRUMENT_INSTRUCTION` in `engine/__init__.py` with regression test `test_bug007_exact_lora_training_instruction_and_starter_caption`, removed `Direct source`, and wired live WebAudio automation scheduling (`73 passed`, `node --check` OK, `tools/gate.py` 7/7).
- **Next:** User restarts Super Studio server and ear-checks piano rendering (`stage2_turbo_super` / `stage2_xl_super`) + live `Fade In` automation playback in `/tmp/super-studio-demo3` (or fresh demo4); in January, begin `WRK-005` on Modal (`daw-instrument-vol`).

## 2026-12-19 — Session 009: Ship `WRK-010` Decoupled Track-Against-Mixer (`render(Track, Mixer) → AudioClip`), Nested Tracks & Validated Automation Curves

### Decisions

- **DEC-013**: Decouple **Time/Arrangement (`Track`)** completely from **Sound-Design/Stage (`Mixer` / `MixBoard`)** and combine them via `render_track_against_mixer(track, mixer) → AudioClip` (`command="arrangement.render"`), with free visual lanes on `Track`, logical `→ channel` routing per clip, reusable nested multi-stem `Track`s, and strict single-track non-overlapping `curve` automation validation (`OverlappingAutomationError`).
  - **Why:** Eliminates the duplicate "Track list + Mixer Channel dropdown" clumsiness discovered during `/tmp/super-studio-demo2` dogfooding, lets one reusable multi-stem section (like `"Chorus"`) be nested across a full song and rendered against multiple Mixers (`Dry Stage` vs. `Wet Room Stage`) without re-gluing clips, and catches accidental conflicting automation curves immediately at write time while cleanly letting outer Tracks override inner nested Tracks.
  - **Rejected:** Merging `Track` and `MixChannel` into one hybrid object (locks every arrangement section to one sound-design state and kills A/B mixing) or allowing silent "last-curve-wins" overlap within a single Track (hides user mistakes).
  - **Reversibility:** High (`mix_channel` still retains optional direct `source_node_id` override and `track.bounce` remains available alongside `arrangement.render`).

### Kaizen

- **Learned:** Graduating worked examples directly into `tests/test_track_against_mixer.py` immediately caught a schema field mismatch (`curve.points` using `beat`/`value` vs. `t`/`v`) before it ever reached the browser, verifying real RMS gain attenuation (`rms_start > rms_end_fade * 4.0`) and transitive stale recompute on curve edits (`71 passed in 7.40s`).
- **Mistakes & mechanism:** Initial `curve` presets used normalized `t`/`v` keys while `_normalize_curve()` expected beat-domain `beat`/`value` keys -> unified on beat-domain `{beat, value, interp}` across `core/kinds.py`, `ui/server.py`, and `ui/static/app.js` (with `t`/`v` fallback) and verified via `test_pos02_automation_fade_out_touching_boundaries_and_stale_recompute`.
- **Next:** Interactive dogfooding of the decoupled 5-lens studio (`Main Arrangement` free lanes, nested `"Chorus"` track, automation curves + overlap guard, 1-click `+ Add Strip` unmapped channels, `Render Track × Mixer`); in January, begin `WRK-005` on Modal (`daw-instrument-vol`).

## 2026-12-19 — Session 008: Ship Spec 006 Phase 2 UI + Multi-Input Sidechain FX (`WRK-009`)

### Decisions

- **DEC-011**: Support multi-input FX modules (e.g., `comp` with optional `sidechain_node_id` / general `inputs` dict) directly inside `fx_chain` structural refs, and model future multi-output FX (crossover/mid-side splitters) via existing `Derivation.output_key` (`derive_many`) rather than inventing a second graph engine.
  - **Why:** Keeps the 95% linear channel strip effortless to use while letting any FX module pull auxiliary signals (like vocal/kick sidechain ducking) with full `CycleError` protection and transitive `stale` propagation, and reuses `derive_many(output_key=...)` natively whenever an FX command emits multiple audio outputs.
  - **Rejected:** Replacing the linear FX rack with a mandatory node-wire patchbay for every simple EQ/compressor (re-introduces spaghetti friction for everyday mixing).
  - **Reversibility:** High (`inputs` dict on FX modules generalizes cleanly to arbitrary named extra inputs).

- **DEC-012**: Keep future **mono & multichannel (`5.1` / Ambisonics)** support zero-cost in the UI via progressive disclosure: treat `channel_layout` (default `"stereo"`) as optional metadata on `AudioClip`/`MixBoard`, let panner controls adapt strictly to the active `MixBoard`'s layout (hidden for `"mono"`, 1D `Decimal` Pan for `"stereo"`, 2D/3D spatial node only if a multichannel board is ever created), and avoid hardcoding `C == 2` inside new DSP routines.
  - **Why:** Preserves a clean stereo-first UI today without locking out authentic mono vocal/bass clips or future spatial/surround rendering.
  - **Rejected:** Building multichannel routing controls into the UI before any hardware/need exists (pure UI bloat) or hardcoding stereo-only assumptions into `core/` schemas.
  - **Reversibility:** High (purely additive optional metadata; no multichannel code implemented prematurely).

### Kaizen

- **Learned:** Hiding unnamed (`name == ""`) private parameter/FX nodes by default in the Provenance Graph (with a `Show hidden (N)` toggle) while offering 1-click `🏷` inline naming (`"Mikä tämä on?"`) directly on Volume, Pan, Send, Seed, and FX Rack controls gives the full power of fine-grained reactive nodes with zero visual clutter.
- **Mistakes & mechanism:** Verified both DSP math (real sidechain ducking energy reduction `rms_first < 0.65 * rms_second` + reverb tail energy) and full HTTP API round-trips (`64 passed in 5.74s`, `node --check` OK, `gate.py` 7/7 in `17.7 ms`).
- **Next:** Interactive browser testing of the 4-lens studio (`MixBoard` submixes, dynamic `+ Send` slots, modular `+ Add FX` + Sidechain, `Render FX` reverb tails, `Bounce Mix`); in January, begin `WRK-005` on Modal (`daw-instrument-vol`).

## 2026-12-19 — Session 007: Ship Spec 006 Phase 1 (`core/` Named/Unnamed Scope + `AudioClip` Lead-In/Tail + `fx.apply` DSP + Recursive `MixBoard`)

### Decisions

- **DEC-010**: Unify the studio around (1) `Node.name` as pure documentation & visibility/sharing scope (`name == ""` = hidden private node with automatic orphan GC on owner delete; `name != ""` = visible shareable node, never the node's ID), (2) `AudioClip` lead-in ("etuhäntä") & tail ("häntä") geometry preserved through `fx.apply` and `track.bounce`, and (3) recursive `mix_board` (which IS itself a Channel) with unlimited dynamic channel-targeted Sends and `effective_content_hash()` staleness propagation across structural refs.
  - **Why:** Allows every parameter (`volume`, `pan`, `send_level`, `seed`, `bpm`) and modular `fx_chain` to be a first-class DAG node without visual graph explosion, eliminates artificial "Aux vs. Bus vs. Submix vs. Mixer" type splits, preserves natural pickup fills and reverb/delay tails across clip boundaries, and catches feedback loops mechanically via `CycleError`.
  - **Rejected:** Hardcoded mixer channel parameters and separate Aux/Bus classes (prevents sharing FX chains or gain nodes and duplicates routing logic).
  - **Reversibility:** High (all new node kinds `fx_chain`, `mix_board` and `realization` `lead_in_sec`/`tail_sec` fields are strictly additive and backward-compatible).

### Kaizen

- **Learned:** Computing `effective_content_hash(node_id)` recursively over structural refs (`mix_board -> mix_channel -> unnamed Decimal gain_node`) and walking structural refs in `topological_order()` + `is_stale()` makes nested submixes and private parameter nodes trigger exact transitive staleness and topologically-ordered `recompute_all_stale()` with zero special cases.
- **Mistakes & mechanism:** Explicitly distinguishing `Node.name` (documentation/sharing, excluded from `content_hash`) from `Node.id` (immutable reference) prevents renaming a parameter from spuriously invalidating rendered audio (`test_pos01_named_unnamed_scope_zero_stale_rename_and_private_gc`, `62 passed`).
- **Next:** Build Spec 006 Phase 2 in `ui/`: wire the new REST endpoints (`rename`, `fx.apply`, `mix.bounce`), hide unnamed nodes by default in the Graph/Outliner (with *"Show hidden"* toggle), add inline *"Mikä tämä on? / Jaa"* naming on parameters/FX chains, dynamic auto-growing `+ Send` slots targeting any channel, and visual lead-in/tail shading on Clips in Tracks.

## 2026-12-19 — Session 006: Ship `WRK-008` Track Arrangement Nodes, Lossless Bounce & Dedicated Tracks Lens (4-Lens Studio)

### Decisions

- **DEC-009**: Model `track` as a first-class editable node kind in the Provenance DAG (holding beat-domain references to `Realization` clips) with its own dedicated **`2 · Tracks & Arrangement`** lens and lossless `track.bounce` derivation into immutable `Realization` nodes.
  - **Why:** Keeps `1 · Composer & Lyrics` completely free of tracklist clutter while giving arrangement a dedicated timeline where any audio clip can be glued at any beat (and reused multiple times), played live with Spacebar just like a clip, and bounced into a provenance-tracked `Realization` that participates in transitive `stale` propagation, `Refresh All Stale`, Mixer strips, and nested submix tracks.
  - **Rejected:** Merging a multi-track timeline back into the Composer canvas (re-creates DAW 1.0's tracklist clutter) or storing tracks outside the DAG (breaks unified provenance and Undo/Redo).
  - **Reversibility:** High (`track` is a registered `NodeKind` in `core/kinds.py` and `track.bounce` is a standard `StudioRunner` derivation).

### Kaizen

- **Learned:** Real user testing immediately exposed two high-leverage ergonomics & correctness wins: `BUG-001` (internal `{"__type__": "decimal"}` hash tags leaking into stored `default_params`/`fx` dicts — fixed cleanly via `normalize_json_value()` + live XPU verification in 11.3 s) and `BUG-002` (zero-latency Spacebar melody preview + playhead + pitch audition). Adding node deletion, topological single/all stale recompute, and the dedicated Tracks lens completed the end-to-end creative loop (`Phrase → Clip → Track → Bounce → Mix`).
- **Mistakes & mechanism:** Adding a real `StudioRunner → AceStepEngine` float `default_params` regression test (`test_bug001_regression_voice_float_default_params_through_runner`) plus a live Intel Arc XPU smoke run prevents payload-type mismatches from slipping past unit mocks again.
- **Next:** Continue interactive UX polishing as needed without locking into production project migrations; when Modal budget refreshes in January, begin `WRK-005` (Finnish forced alignment + Stage 5 distillation dataset on `daw-instrument-vol`).

## 2026-12-19 — Session 005: Ship `WRK-004` 3-Lens Studio UI, Stdlib HTTP API & WebAudio FX Rack (`ui/`)

### Decisions

- **DEC-008**: Build `ui/` on Python stdlib `ThreadingHTTPServer` + zero-build vanilla ES6 & live WebAudio DSP rather than pulling FastAPI/Node/React bundler toolchains.
  - **Why:** Runs immediately on any local Python 3.10+ interpreter (`python3 -m ui --port 8787`), boots in `< 30 ms`, keeps the entire 3-lens studio (`Composer`, `Provenance Graph`, `Mixer + Horizontal FX Rack`) transparent and easy to iterate on, and enables fast real-HTTP offline tests without external packages.
  - **Rejected:** FastAPI + Vite/React SPA (missing `fastapi` in `.venv`, adds build latency and dependency drift before real studio UX feedback is gathered).
  - **Reversibility:** High (clean JSON REST API contract in `specs/004-studio-ui-and-mixer-fx.md` allows swapping either frontend or ASGI server independently).

### Kaizen

- **Learned:** Completing `WRK-001` through `WRK-004` in sequential `WIP = 1` spec-first slices produced a complete, playable local studio (52 offline tests in ~3 s, 12.9 ms pre-commit gate) with zero external web dependencies before spending a single euro on Month-2 Modal training.
- **Mistakes & mechanism:** Checking for `fastapi` upfront before writing `ui/server.py` avoided a broken import dependency and led to a cleaner zero-dependency stdlib server verified end-to-end over real HTTP sockets (`tests/test_studio_ui_api.py`).
- **Next:** Human interactive browser + ear-check session (`python3 -m ui --port 8787`) to test real composing ergonomics and live ACE-Step XPU renders; when Modal budget refreshes in January, begin `WRK-005` (Finnish forced alignment + Stage 5 distillation dataset on `daw-instrument-vol`).

## 2026-12-19 — Session 004: Ship `WRK-003` Named DAG Tags, `AudioEngine` Protocol & ACE-Step Bridge

### Decisions

- **DEC-007**: Make project-level configuration (e.g., `project.bpm`, `project.key`, `project.master`) **Named DAG Tags** pointing to canonical nodes (including derived nodes like `finnish.detect_key`) rather than separate project metadata fields, and wire all rendering through `StudioRunner` + pluggable `AudioEngine` protocol with pre-GPU idempotent caching.
  - **Why:** Unifies the entire studio around one provenance model: editing the `Decimal` node tagged `project.bpm` automatically propagates `stale` to every rendered `Realization`, and `detect_key`'s output can drive `project.key` directly. Pre-GPU `find_derived()` avoids redundant 20-second renders on identical recipes, and keeping `AceStepEngine` behind `AudioEngine` lets Month 2's SVS/SVC snap in cleanly.
  - **Rejected:** Storing `bpm`/`key` as ad-hoc mutable project header fields outside the DAG (which would break unified provenance and staleness tracking).
  - **Reversibility:** High (tags are a clean `{tag -> node_id}` map inside `ProvenanceGraph` with full Undo/Redo and JSON persistence).

### Kaizen

- **Learned:** Checking `~/daw/workers/super_instrument_worker.py` before writing `engine/acestep_worker.py` ensured the Intel Arc XPU VAE VRAM patch (`get_effective_free_vram_gb` fix, 2–4 s vs 95 s) and warm `--serve` persistent worker pattern carried over cleanly without pulling any `daw_core` dependency.
- **Mistakes & mechanism:** Traps `T01` (`[Chorus]` vocal prefix), `T03` (separate instrument vs. vocal LoRAs), `T04` (pre-render Finnish syllable overflow warning), and `T06` (single-GPU render lock) are now mechanically enforced in `engine/acestep_bridge.py` and verified by `tests/test_engine_bridge.py` (`47 passed in 0.25s`).
- **Next:** Draft `specs/004-studio-ui-and-mixer-fx.md` and build `WRK-004` — the 3-Lens Studio UI (`ui/`): Composer/Lyrics Canvas, interactive Provenance Graph (with Named Tags & 1-click Thaw/Fork), and Mixer (clean Channel Strips + bottom horizontal WebAudio FX Rack).

## 2026-12-19 — Session 003: Ship `WRK-002` Finnish Syllabifier, IPA G2P & Key Detector (`engine/finnish.py`)

### Decisions

- **DEC-006**: Keep `engine/finnish.py` pure Python stdlib (rule-based Finnish phonology + duration-weighted Krumhansl-Schmuckler key profiles) rather than pulling heavy external G2P binaries (`espeak-ng` / `phonemizer`).
  - **Why:** Finnish orthography-to-phoneme rules are ~99% regular (long vowels, geminates, initial-only `ie/uo/yö` opening diphthongs, `ng -> ŋː`, `nk -> ŋk`, `v -> ʋ`), so pure stdlib runs in `< 1 ms` with zero OS/system binary fragility across both local Arc XPU studio and Modal training containers.
  - **Rejected:** Requiring `espeak-ng` C libraries in `engine/` (brittle cross-platform install, loses syllable-aligned velar assimilation, and breaks sub-second offline tests).
  - **Reversibility:** High (an optional compound-word lexicon or neural aligner in `WRK-005` can layer on top without changing function signatures).

### Kaizen

- **Learned:** Separating Finnish opening diphthongs (`ie, uo, yö`, valid only in the initial syllable) from closing diphthongs (`ai..öy`) accurately splits both `yö-hön`/`huo-ne` and non-initial hiatus forms like `pil-vi-en` and `kuo-ri-äy-ri-äi-nen` in one pass. On the real 30-note `piano.daw` melody, duration-weighted Krumhansl-Kessler + diatonic coverage cleanly picks `C# major` (`in_scale_ratio = 1.0`).
- **Mistakes & mechanism:** Initial manual syllable count in `test_pos04` miscounted 25 syllables as 27; letting `pytest` verify the exact syllabified output caught it immediately (`42 passed in 0.12s`).
- **Next:** Draft `specs/003-engine-protocol-and-dag-tags.md` incorporating the founder's **Named DAG Tags** idea (e.g. `project.bpm -> node_id`, `project.key -> node_id` so the DAG itself defines all project settings) and implement `WRK-003` (`AudioEngine` protocol + ACE-Step Stage 5 / 2B Turbo bridge).

## 2026-12-19 — Session 002: Ship `WRK-001` Extensible Immutable-Derivation & Thaw DAG (`core/`)

### Decisions

- **DEC-005**: Generalize `core/` into an extensible `NodeKindRegistry` (including primitive `text` and canonical `decimal` nodes) with strictly immutable multi-output `Derivation(command, inputs, output_key, params)`, idempotent derivation via `recipe_hash`, and explicit `thaw()` editable copies carrying a detachable `ThawOrigin`.
  - **Why:** Allowing primitives (`text`, `decimal`) and future custom node kinds to participate directly in the DAG eliminates schema churn, multi-output `output_key` supports commands that yield multiple artifacts at once, immutability keeps provenance truthful and idempotent, and `thaw()` + `detach_thaw_origin()` gives a safe, explicit workflow for hand-editing AI-generated notes or lyrics.
  - **Rejected:** Hardcoding only 5 mutable domain classes (`SongMap`, `Phrase`, `Voice`, `Realization`, `MixChain`), which would allow silent in-place corruption of derived artifacts and block future node types.
  - **Reversibility:** Medium (core graph contract; clean JSON `schema_version = "super-studio-dag-v1"` and extensible kind registry minimize future migrations).

### Kaizen

- **Learned:** Making `Decimal` canonicalization strip trailing zeros without scientific notation (`120.00 -> "120"`, `0.8200 -> "0.82"`) and keeping UI `metadata` outside `content_hash` eliminates false staleness triggers while preserving exact arbitrary-precision hashing. Transitive `is_stale()` propagation is essential for multi-hop pipelines (`text -> syllables -> audio`).
- **Mistakes & mechanism:** Caught Hugging Face YAML frontmatter rejecting `license_name` with spaces when `license: cc-by-nc-sa-4.0` is already a built-in SPDX tag -> removed `license_name` in `tools/publish_loras.py` and `~/super-studio-loras/README.md`, and wired `DEFAULT_HF_REPO = "henrituhola/super-studio-loras"` into `engine/registry.py`.
- **Next:** Draft `specs/002-finnish-g2p-key.md` and execute `WRK-002` (Finnish syllabifier, IPA G2P & Krumhansl key detector in `engine/finnish.py`).

## 2026-12-19 — Session 001: Found `super-studio` (Lean Level 2) & Port Proven `engine/` Core

### Decisions

- **DEC-001**: Start `super-studio` as a fresh repository rather than refactoring `~/daw` v1 in place.
  - **Why:** `~/daw` v1 embeds `Track -> Clip -> Take` deeply across `daw_core`, `server.py`, and 2,600+ lines of `app.js`, plus a 4,146-line `modal_train.py`. Starting clean avoids v1 schema drag while preserving `~/daw` intact as the working archive for *Autonominen Kaaos*.
  - **Rejected:** In-place rewrite inside `~/daw` (high risk of breaking v1 projects and unconsciously copying v1 UI assumptions).
  - **Reversibility:** High (shared Modal volume `daw-instrument-vol` and local `~/daw/loras/` remain directly reusable).

- **DEC-002**: Adopt Lean **Level 2** governance (`AGENTS.md <= 75L`, `WORK.md` WIP=1, `BUGS.md`, rolling `JOURNAL.md <= 10`, `specs/`, sub-second `tools/gate.py` with `core/` boundary enforcement).
  - **Why:** Multi-session engine + UI build needs pre-code seam specs, fault-first tracking, and a mechanical `core/` boundary gate without premature Level 3 swarm DAG ceremony.
  - **Rejected:** Level 1 (too thin for multi-module provenance + audio engine); Level 3 swarm DAG (`BOARD.md` + disjoint `owns` adds waste while working solo `WIP = 1`).
  - **Reversibility:** High (can graduate to Level 3 cleanly if parallel agent waves are introduced later).

- **DEC-003**: Make `core/` a pure-Python **Provenance-First DAG** (`SongMap`, `Phrase`, `Voice`, `Realization`, `MixChain`) with zero `ui/` or ML/GPU imports.
  - **Why:** Solves DAW 1.0's root UX/architecture failures (bolt-on read-only provenance, tracklist-first friction, lost edits, hidden lyrics) and guarantees `< 1 s` deterministic offline testing.
  - **Rejected:** Classic `Track -> Clip -> Take` timeline model as primary data structure (relegates provenance to an audit log and forces every sketch into a track).
  - **Reversibility:** Medium (core data model; locked by `specs/001-provenance-dag.md` before coding).

- **DEC-004**: Separate the audio engine into specialized lightweight models (Finnish IPA+F0 SVS ~50–100M + Zero-Shot SVC ~100M + lightweight stem synth) while bridging existing ACE-Step Stage 5 / 2B Turbo weights immediately.
  - **Why:** Using a 4B full-song diffusion model to synthesize one dry stem wastes ~90% capacity, runs 15–25 s/clip, and still guesses syllable timing implicitly.
  - **Rejected:** Switching to YuE (7B+1B autoregressive LLM — heavier and slower than ACE-Step); discarding Stage 5 weights before Month-2 Modal budget arrives.
  - **Reversibility:** High (`AudioEngine` protocol keeps backends swappable).

### Kaizen

- **Learned:** Real use of `~/daw` v1 (`piano.daw` + producing a 9-track album) proved that the symbolic-guided Super-Instrument paradigm works musically, while revealing that DAW UX (auto-save, tracklist dominance, late provenance) and vocal alignment (implicit diffusion vs. explicit IPA+F0) are the two biggest levers for generation 2.
- **Mistakes & mechanism:** In `~/daw` v1 we had no pre-commit structural/boundary gate and let `app.js` wipe unsaved notes on track click and `modal_train.py` balloon to 4,146 lines -> installed `tools/gate.py` (`G01..G07` incl. `G06-core-boundary` + `--self-test`), `.githooks/pre-commit`, `AGENTS.md` traps `T01..T06`, and pre-code `specs/001-provenance-dag.md`.
- **Next:** Review `CHARTER.md` and `specs/001-provenance-dag.md` with founder, then execute `WRK-001` (implement `core/` Provenance-First DAG + offline tests).
