# Work Queue (`WORK.md`)

> Rule: **WIP Limit = 1** in `## Now`. Every active card must name a real problem in `Because:`, a verifiable `Postcondition:`, and a `Spec:` for shared seams.

## Now (WIP Limit: 1)

### WRK-005: [Modal — Month 2] Finnish Forced Alignment + Stage 5 Distillation Dataset
- **Because:** Training a lightweight ~80M SVS model requires phoneme-level timestamps and clean Finnish singing pairs; we already hold 6,920 high-bandwidth Finnish clips + 48 kHz GTSinger on Modal volume `daw-instrument-vol`.
- **Postcondition:** Modular Modal scripts (`engine/training/`) align `/vol/finnish_vocal_hq` to IPA + F0 and optionally generate 500–1,500 CER<2% / `oct_fold`>0.90 distilled 48 kHz Finnish singing clips on `daw-instrument-vol`.

## Next (Ordered Next-Generation Roadmap)

### WRK-006: [Modal — Month 2] Lightweight Finnish Flow-Matching SVS (~50–100M) + Zero-Shot SVC
- **Because:** ACE-Step 4B XL takes 15–25 s/clip and still guesses syllable alignment implicitly; a dedicated ~80M IPA+F0 SVS + ~100M SVC renders deterministic Finnish singing in ~0.5–2 s with consistent artist timbre across a full album.
- **Postcondition:** Local offline SVS+SVC engine passes Finnish singing CER `< 3%`, pitch fidelity `> 0.92`, `< 3 s` render latency on local Arc XPU/CPU, and ear-check on `piano.daw` + *Katkarapukonsertto* stress test.

### WRK-007: [Modal — Month 2+] Lightweight Stem Synth (~150–400M / DDSP + Neural Re-Amp) & Context Conditioning
- **Because:** Replacing 2B/4B full-song models for individual dry instruments (URMP + GuitarSet) slashes VRAM from ~16 GB to `< 4 GB` and enables lightweight cross-element groove/harmony context conditioning.
- **Postcondition:** Single-instrument stem engine renders piano/bass/strings/guitar in `< 3 s` with chroma fidelity `> 0.90` and fits concurrently in memory alongside SVS.

## Done

### WRK-010: Decoupled Track-Against-Mixer Rendering, Nested Tracks & Non-Overlapping Automation Curves
- **Because:** Stress-testing `/tmp/super-studio-demo2` showed that bouncing a Track and then manually wiring it into a MixChannel dropdown created duplicate parallel lists and friction; Track (Time/Arrangement) and Mixer (Stage/Sound Design) needed to be decoupled cleanly via `render(Track, Mixer) → AudioClip`.
- **Spec:** `specs/007-track-against-mixer.md`
- **Postcondition:** `core/` adds `curve` node kind, `OverlappingAutomationError`, multi-lane `track` (`lanes`, `clips` supporting nested `track`s + logical `channel` routing, `automations` with strict single-track non-overlap validation), and `mix_channel.channel_key`; `engine/` adds per-sample `evaluate_automation_samples()` + `render_track_against_mixer()` (`command="arrangement.render"`, unmapped channel passthrough warning, outer-overrides-inner nested automation, transitive stale recompute); `ui/` adds `/api/commands/render-arrangement`, atomic `/api/commands/add-automation`, free visual lanes + nested track & automation SVG timeline in Lens 3, and decluttered `channel_key` strips + 1-click `+ Add Strip` unmapped banner in Lens 4 (`71 passed`, `node --check` OK, `tools/gate.py` + `--self-test` green).

### WRK-009: Unified Named/Unnamed Nodes, Lead-In/Tail AudioClips, Modular Sidechain FX & Recursive MixBoard UI
- **Because:** Making every parameter (`volume`, `pan`, `send_level`, `seed`), `fx_chain`, `track`, and `mix_board` a live DAG node required clean unnamed/private visibility scoping (`name` = documentation, never `id`), lead-in/tail audio clip geometry, multi-input FX (sidechain compression), and dynamic channel-targeted Sends.
- **Spec:** `specs/006-unified-nodes-clips-and-mixer.md`
- **Postcondition:** Full stack shipped (`core/` named/unnamed scope + private auto-GC + structural-ref cycles & `effective_content_hash`, `engine/mixer_dsp.py` 8-module FX + sidechain + `lead_in_sec`/`tail_sec` + recursive `mix_board` bounce, `ui/` MixBoard switcher, auto-growing `+ Send` slots, modular `+ Add FX` + Presets + Sidechain picker + `✦ Render FX` + inline `🏷` naming + hidden private nodes by default); `64 passed`, `node --check` OK, `tools/gate.py` + `--self-test` green.

### WRK-008: Track Arrangement Nodes, Lossless Track Bounce & Dedicated Tracks Lens
- **Because:** Composing individual clips needed a clean way to create tracks, glue/position rendered audio clips at arbitrary beats, play a track just like an audio clip, and bounce arrangements without turning the Composer back into a cluttered DAW 1.0 tracklist.
- **Spec:** `specs/005-tracks-and-arrangement-lens.md`
- **Postcondition:** `core/kinds.py` registers `"track"`; `engine/runner.py` implements lossless 48 kHz `bounce_track()` with pre-bounce idempotency + transitive `recompute_all_stale()` support; `ui/` adds `POST /api/commands/bounce-track` and dedicated **`2 · Tracks & Arrangement`** lens (drag/drop & paste clips, horizontal drag reposition, live Spacebar multi-clip WebAudio playback + playhead, 1-click Bounce); verified via `tests/test_tracks.py` + `node --check` + `tools/gate.py`.

### WRK-004: 3-Lens Studio UI Prototype (`ui/` — Composer Canvas, Provenance Graph, Mixer + Bottom FX Rack)
- **Because:** A giant tracklist dominates composing and hides recipes; separating the Composer/Lyrics canvas, interactive Provenance Graph, and Mixer (clean Channel Strips + horizontal WebAudio/DSP FX Rack) directly solves DAW 1.0's UX failures.
- **Spec:** `specs/004-studio-ui-and-mixer-fx.md`
- **Postcondition:** Zero-dependency stdlib HTTP server (`ui/server.py`, `python3 -m ui`) + 3-lens web frontend (`ui/static/{index.html,styles.css,app.js}`) with zero-loss debounced auto-save, Undo/Redo, interactive piano roll + live Finnish syllable/IPA guard, draggable Provenance Graph with `Thaw`/`Detach`/`Fork`/`Bind Tag`, and live WebAudio horizontal FX Rack (`HPF -> EQ3 -> Comp -> Room`); verified via `node --check`, `52 passed`, and `tools/gate.py` green.

### WRK-003: Engine Protocol, Named DAG Tags & ACE-Step Stage 5 / 2B Turbo Bridge
- **Because:** Before Modal budget refreshes for SVS 2.0 training (~1 month), `super-studio` needed Named DAG Tags (`project.bpm`, `project.key`), a swappable `AudioEngine` protocol, and a clean bridge to `henrituhola/super-studio-loras` enforcing traps T01/T03/T04/T06.
- **Spec:** `specs/003-engine-protocol-and-dag-tags.md`
- **Postcondition:** `core/graph.py` supports undoable JSON-persisted Named DAG Tags + `find_derived`; `engine/{store,protocol,acestep_worker,acestep_bridge,runner}.py` implement content-addressed WAV storage, instant `GuideSynthEngine`, Intel Arc XPU ACE-Step Dual-LoRA bridge (enforcing T01/T03/T04/T06), and `StudioRunner` with pre-GPU idempotent caching (`47 passed in 0.25s`, `tools/gate.py` + `--self-test` green).

### WRK-002: Finnish Syllabifier, IPA G2P & Auto Key-Detector (`engine/finnish.py`)
- **Because:** `piano.daw` failed silently because 28 Finnish syllables were crammed onto 16 notes and project key stayed `C` on a `C#` melody; both Stage 5 and future SVS need deterministic Finnish syllabification, IPA phonemes, and key detection from MIDI notes.
- **Spec:** `specs/002-finnish-g2p-key.md`
- **Postcondition:** Pure-stdlib `engine/finnish.py` implements Finnish syllabification (long vowels, closing vs. initial-only opening diphthongs, hiatus, hyphens/apostrophes), IPA G2P (`ä/ö/y`, length `ː`, geminates, `ng/nk` velar assimilation), syllable-to-note overflow guard, and duration-weighted Krumhansl-Schmuckler key detection (`piano.daw` → `C# major`, `in_scale_ratio=1.0`; `42 passed in 0.12s`, `tools/gate.py` green).

### WRK-001: Implement pure Python Provenance-First Extensible DAG in `core/`
- **Because:** In `~/daw` v1, forcing every musical idea into `Track -> Clip -> Take` with bolt-on read-only provenance caused silent note loss, hidden lyrics (`piano.daw`), and required ad-hoc Python scripts to upgrade songs to Stage 5.
- **Spec:** `specs/001-provenance-dag.md`
- **Postcondition:** `core/` implements extensible `NodeKindRegistry` (including `text`, `decimal`, `song_map`, `phrase`, `voice`, `realization`, `mix_channel`, `mix_chain`), immutable multi-output `Derivation` with idempotent `derive()`/`derive_many()`, explicit `thaw()` + detachable `ThawOrigin`, transitive `stale` propagation, Undo/Redo, and atomic JSON persistence (`17 passed in 0.13s`, `tools/gate.py` + `--self-test` green).

### WRK-000: Initialize `super-studio` with Lean Level 2 scaffold & proven `engine/` ports
- **Because:** Starting `super-studio` cleanly from `~/daw` v1 lessons without carrying `Track -> Clip -> Take` technical debt or a 4,100-line training monolith.
- **Postcondition:** `CHARTER.md`, `AGENTS.md`, `WORK.md`, `BUGS.md`, `JOURNAL.md`, `specs/001-provenance-dag.md`, `docs/gates.md`, `tools/gate.py` (`--self-test` green), `.githooks/pre-commit`, and ported `engine/{guide_synth,eval,lora_utils}.py` pass `pytest` offline.
