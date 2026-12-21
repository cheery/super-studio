# Work Queue (`WORK.md`)

> Rule: **WIP Limit = 1** in `## Now`. Every active card must name a real problem in `Because:`, a verifiable `Postcondition:`, and a `Spec:` for shared seams.

## Now (WIP Limit: 1)

*(Queue open — `WRK-017-p1` done; ready for `WRK-017-p2` Gesso Studio vertical slice `python3 -m ui --gesso`.)*

## Next (Ordered Next-Generation Roadmap)

### WRK-007-full: [Modal — Month 3] Expressive Neural Drums & Percussion + Cross-Element Context-Conditioned Stem Synth (~200–300M)
- **Because:** `WRK-007-light` covered 12 pitched instruments with zero drums/percussion (not even a triangle!), yet expressive drumming (ghost notes, hi-hat sizzle/openness, rimshots, brush/cymbal swells, percussion, and band-locked groove micro-timing) is central to cohesive full-band music; training dedicated neural drums & percussion from `daw-instrument-vol:/vol/slakh2100/train` (`is_drum: true` dry studio kits + GM percussion including triangle/tambourine/shaker) plus cross-element groove/harmony context conditioning (piano/bass/drums listening to each other & vocals) completes the full local Super-Instrument 2.0 band without 4B models (optionally paired with a lightweight local GM drum/percussion sketch engine for instant zero-GPU prototyping).
- **Postcondition:** Expressive neural drum/percussion + context-conditioned stem synth renders cohesive multi-stem grooves with ghost-note/cymbal dynamics and harmonic lock, fitting concurrently in local XPU memory alongside SVS 2.0.

### WRK-012: [Modal — Month 3] Streaming MIDI-to-Score Partituuri Transcriber (Inverse of `WRK-011`)
- **Because:** Standard DAW grid quantization destroys rubato, triplets, and voice separation unless you play to a rigid click; the natural inverse of `WRK-011` (`Score → Human Performance`) is a lightweight streaming neural model (`~5–10M`) that listens continuously to free-time MIDI input, tracks tempo/beat phase without a metronome, segments phrases into musical groups, separates voices/hands, and outputs clean quantized Super Studio `phrase` nodes (and Gestate `.notes`) while preserving original expressive timing offsets.
- **Postcondition:** Trained on aligned score↔performance MIDI (e.g. ASAP + Slakh2100 with synthetic rubato, `~$0.50` on Modal `L4`), verified streaming rolling-window MIDI listener outputting clean beat-aligned score phrases + voice separation into Super Studio & Gestate.

### WRK-013: [Modal — Month 3] SVS v3 Continuous Emotional Timbre Control (`Loudness + Effort/Brightness + Breathiness`)
- **Because:** `finnish_svs_v2` conditions frame-by-frame only on phonemes + F0 (guessing uniform loudness and vocal-fold effort across a phrase) and excluded GTSinger's `Pharyngeal`/`Breathy` expressive subsets; adding the exact 3 continuous physical control curves already produced by `WRK-011` (`amplitude`, `brightness`, `noisiness`, trained with 20% conditioning dropout so consonants stay crisp) unlocks continuous whisper → intimate → belting/gritty emotional transitions within a single phrase via a macro slider or Super Studio `curve` automation.
- **Postcondition:** Fine-tuned `finnish_svs_v3.pt` (~30 min on `L40S`, `~$1.00`) from `v2` incorporating GTSinger `Breathy` + `Pharyngeal` + frame-level loudness/effort/breathiness conditioning driven directly by `GestureController v1` (`style="vocal"`) or UI `curve` nodes, verified by Finnish CER + ear-check across intimate-to-climax phrases.

### WRK-014: Portable WASM Gesture-Controlled Synth Cartridges (`gestate/audiowasm` + `WasmSynthEngine` + Browser `AudioWorklet`)
- **Because:** Sharing custom `gestate` synthesizers (and playing them inside Super Studio's DAG/Mixer alongside SVS 2.0 and Stem Synth) currently requires running `gestate` externally and exporting static envelopes; wrapping Gestate's exact `render_block(state, out, want, slots)` `.wasm` ABI with a forward-compatible named gesture binding manifest (`cartridge.json`) lets any ~15 KB `.wasm` instrument run sandboxed both offline (`< 50 ms` via V8 WebAssembly) and live in the browser `AudioWorklet`, automatically scaling as `GestureController` gains richer expressive channels (`v2/v3`).
- **Spec:** `specs/013-wasm-gesture-synth-cartridges.md`
- **Postcondition:** Shipped `engine/{wasm_cartridge,wasm_synth_engine}.py` + `engine/wasm_worker.mjs` + `tools/export_gestate_cartridge.py` + UI cartridge picker/importer & dynamic knob sliders + `tests/test_wasm_cartridge.py`, verified bit-exact parity on a live exported `gestate` violin cartridge driven by `models/gesture_controller_v1.pt` inside Super Studio (`pytest` + `tools/gate.py` 7/7 green).

### WRK-015: Composer Phrase Editor Ergonomics (Octave/Transpose, Multi-Select/Copy-Paste, Chord Palette, Step Sequencer & Staff View)
- **Because:** Real composing in `/tmp/oma-biisi` showed that although the DAG makes phrase reuse clean, editing notes inside a phrase still lacks fast everyday musical operations: shifting notes/phrases ±1 octave (e.g., into Baritone or Basso Profundo) or ±1 semitone, marquee/Shift multi-note selection with group drag & copy/paste/duplicate, quick chord/arpeggio entry, and alternate Step Sequencer & Staff notation views over the same canonical `phrase` notes.
- **Postcondition:** Piano Roll supports ±12 / ±1 transpose buttons & shortcuts, marquee + Shift-click multi-selection with group move & `Ctrl+C`/`Ctrl+V`/`Ctrl+D` copy/paste/duplicate, 1-click chord/arpeggio palette, and toggleable Piano Roll / Step Sequencer / Musical Staff views over the exact same canonical `phrase` node with full Undo/Redo (`node --check`, UI API tests, and `tools/gate.py` 7/7 green).

### WRK-016: Procedural Preset & Euclidean Rhythm Phrase Generators (DAG-Derived & Thawable)
- **Because:** Hand-drawing repetitive rhythms, walking basslines, arpeggios, and drum patterns is slow, and Super Studio's Provenance DAG already supports live parametric derivations and explicit `thaw()` editing — making generative preset phrases (Bjorklund Euclidean rhythm generator `E(k, n, rot)`, chord-progression arpeggiator, bassline/comping presets) a natural first-class DAG superpower.
- **Postcondition:** Pure-Python generators in `core/`/`engine/` produce deterministic derived `phrase` nodes from editable `Decimal`/chord parameters (`E(k, n, rot)`, swing, velocity accents, scale/chord voicing) with instant UI creation, live parameter re-derivation, and 1-click `Thaw` into manual Piano Roll editing (`pytest` + `tools/gate.py` 7/7 green).

## Done

### WRK-017-p1: Native Zero-GIL Live Audio Engine (`engine/live_audio.py` + `studio_audio_slots.c` on Gestate `host.c`) + Gesso `SPEC-020` Phase 0
- **Because:** Moving Super Studio off browser HTML/WebAudio onto a headlessly-testable Gesso desktop UI required (1) Gesso Protocol v3 (`ShellPolicy`, `screen_commands`, named `HitRegion`s, reusable `TextEditBuffer`/multi-line `TextArea`/`Dropdown`/`SegmentedTabs`/`ScrollArea`, coalesced `patch_overlay`, and display-free `HeadlessSession`) and (2) a native zero-GIL real-time audio engine reusing `~/gestate/gestate/host.c` with headless PCM/tap verification.
- **Spec:** `specs/014-gesso-studio-ui-and-gestate-audio.md` (+ `~/gesso/specs/020-interactive-app-surface-and-headless-session.md`)
- **Postcondition:** Shipped `WRK-022` (`SPEC-020`) in `~/gesso` (`79/79` Rust tests, `14/14` Python tests, `0` warnings, `8/8` gates, golden PNG visually inspected) and shipped `engine/native/studio_audio_slots.c` + `engine/live_audio.py` + `tests/test_live_audio.py` in `super-studio` (`5/5` passed in `1.09s`, including automation fade RMS, `< 10 ms` click-free fader/mute/solo, 40 ms `publish()` crossfade, scheduled + held-transport audition synth, `GESTATE_HOST_TAP` sink capture, and end-to-end `gesso.HeadlessSession` + `LiveAudioEngine` cross-repo smoke test; `tools/gate.py` 7/7 green).

### WRK-011: Neural Expressive Gesture Controller (~5.75M Flow-Matching MIDI → 6-Ch 100 Hz Performance Signals)
- **Because:** Synthesizers like `gestate` (and modular CV / MPE / physical models) sound mechanical with fixed LFO vibrato and static ADSR envelopes, while real human phrasing couples pitch glides/vibrato, bow/breath amplitude swells, brightness bloom, rosin/breath noise, onset articulation, and voicing pauses jointly; a compact ~5.75M OT-CFM gesture controller trained on real URMP + GTSinger + Slakh2100 solo performances isolates that expressive control into a universal format (`super-studio-gesture/v1`) independent of any specific synth.
- **Spec:** `specs/012-neural-gesture-controller.md`
- **Postcondition:** Shipped `engine/{gesture_schema,gesture_model,gesture_engine}.py` + `engine/training/modal_gesture_train.py` + `tools/gestate_violin_demo.py` + `tests/test_gesture_controller.py`, cached ~6,400 real human performance segments across all 6 styles (`URMP 2,608 + GTSinger 3,008 + Slakh`), trained **`5.75M` `GestureFlowModel`** on Modal `L4` (`best/model.pt` at `step 6,000`, **`val_loss = 0.1270`**, `vib_std = 42.0c vs GT 44.0c`, `amp_rng = 0.946 vs GT 0.945`), downloaded & verified `models/gesture_controller_v1.pt` (`46.1 MB`, `238 ms` / 10s on local Arc XPU), and ear-verified live `gestate` A/B renders across Violin, Flute, and Horn (`/tmp/gestate-gesture-6k/`).

### WRK-007-light: [Modal — Month 2] Lightweight ~58.5M Polyphonic MIDI-to-Stem Flow-Matching Synth
- **Because:** Rendering individual dry backing instruments (Piano, Upright Bass, Strings, Guitar, Cello, Organ) via ACE-Step 4B XL consumes ~16 GB VRAM (`T06` blocks concurrent SVS rendering) and imparts heavily compressed pop-mix timbre; a dedicated ~58.5M polyphonic MIDI piano-roll Flow-Matching DiT + BigVGAN-v2 fits in `< 1.2 GB` VRAM concurrently with SVS 2.0 and renders expressive dry studio stems.
- **Spec:** `specs/011-lightweight-midi-stem-synth.md`
- **Postcondition:** Pre-cached **24,136** active 12s MIDI-aligned dry studio segments (~80 h across 12 instrument classes from `slakh2100/train` + `urmp`, `0` errors, ~$0.49 on 4× L4), trained **58.5M `StemFlowModel`** (`25k` steps, `best_val_loss = 0.1163`, 55 min on L40S ≈ ~$1.82; `piano_ballad chroma=0.9715`, `acoustic_guitar=0.9568`, `mean=0.8983`), shipped `engine/{stem_planner,stem_model,stem_worker,stem_engine}.py` + UI controls + seamless `tail_sec`/cosine-fade transitions, and verified live 100% Super-Instrument 2.0 renders on local Arc XPU (*Yön Kirkas Kaiku*, *Ruudun Valossa*, *Keinotekoinen Blues* with zero 4B models — user ear-check verdict: *"kylmiä väreitä"*, more expressive than 4B instruments!).

### WRK-006: [Modal — Month 2] Lightweight Finnish Flow-Matching SVS (`78.9M` v1+v2) + Flow-Matching Expression + Zero-Shot SVC
- **Because:** ACE-Step 4B XL takes 15–25 s/clip and guesses syllable alignment implicitly; a dedicated ~78.9M IPA+F0 SVS with zero-shot timbre conditioning and learned singing expression renders deterministic, dry, studio-mixable Finnish singing in ~3.5 s on local Intel Arc XPU.
- **Spec:** `specs/009-finnish-flow-matching-svs.md`, `specs/010-svs-v2-human-singing-and-flow-expression.md`
- **Postcondition:** Shipped `engine/{svs_planner,svs_model,svs_expression,svs_flow_expression,svs_worker,svs_engine}.py` + `engine/training/{gtsinger_prep,modal_svs_train,modal_svs_v2}.py` + seamless `tail_sec`/cosine-fade Track transitions + `tools/generate_svs_showcase.py`. Trained `v1` (40k L40S, ~$3.86) and `v2` cross-lingual human-singing fine-tune (1,770 GTSinger 48 kHz studio singing clips with zero-pollution `<pad>` loss masking, 12k L40S, new record `finnish_val_loss = 0.1913`, ~$1.70) + `7.4M` Flow-Matching F0 & `2.0M` beat-locked Duration expression (`97.00%` exact pitch, `10–14c` median error). Verified on 2-minute local Intel Arc XPU showcase *Yön Kirkas Kaiku* (`93.86% oct_fold`, `11.5c` med error, `3.82 s/clip` warm) — **user ear-check verdict: better than ACE-Step 4B XL!**

### WRK-005: [Modal — Month 2] Finnish Forced Alignment + Stage 5 Distillation Dataset
- **Because:** Training a lightweight ~80M SVS model requires phoneme-level timestamps and clean Finnish singing pairs; we already hold 6,920 high-bandwidth Finnish clips + 48 kHz GTSinger on Modal volume `daw-instrument-vol`.
- **Spec:** `specs/008-finnish-alignment-and-f0.md`
- **Postcondition:** Shipped modular pure-Python + Modal pipelines (`engine/training/{alignment,modal_align,distill,modal_distill}.py`): aligned **6,915/6,920 (`99.93%`, `16.333 h`, `mean_ok_align_score=0.9425`)** Finnish HQ clips to 55-token canonical Finnish IPA + 100 Hz `torchfcpe` F0 (`daw-instrument-vol:/vol/aligned/finnish_vocal_hq`, ~$0.23 on L4), and distilled **1,129/1,500 (`75.27%`, `3.25 h`, `167 strict_gold + 564 gold + 398 silver`, `mean_cer=1.44%`, `mean_fcpe_oct_fold=0.8300`)** aligned 48 kHz Finnish singing clips across 8 personas (`daw-instrument-vol:/vol/aligned/finnish_distill_stage5`, ~$2.81 on L40S); offline `test_alignment.py` + `test_distill.py` + `tools/gate.py` 7/7 green.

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
