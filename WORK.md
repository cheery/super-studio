# Work Queue (`WORK.md`)

> Rule: **WIP Limit = 1** in `## Now`. Every active card must name a real problem in `Because:`, a verifiable `Postcondition:`, and a `Spec:` for shared seams.

## Now (WIP Limit: 1)

### WRK-003: Engine Protocol + ACE-Step Stage 5 / 2B Turbo Bridge (`engine/acestep_bridge.py`)
- **Because:** Before Modal budget refreshes for SVS 2.0 training (~1 month), `super-studio` must already render real music immediately using our existing local `~/super-studio-loras` (`henrituhola/super-studio-loras`) weights via a clean engine interface, and connect cleanly to DAG nodes (including named DAG tags like `project.bpm` / `project.key`).
- **Spec:** `specs/003-engine-protocol-and-dag-tags.md` *(to write before coding)*
- **Postcondition:** `Realization` nodes render cleanly through a pluggable `AudioEngine` protocol with smart defaults (`[Chorus]` for singing, 32 steps, `decoder_scale=0.82`, `lyric_lora_scale=1.0`, instrument LoRA for non-vocals), pre-render Finnish syllable/key checks, and exact DAG provenance capture.

## Next (Ordered Next-Generation Roadmap)

### WRK-004: 3-Lens Studio UI Prototype (`ui/` — Composer Canvas, Provenance Graph, Mixer + Bottom FX Rack)
- **Because:** A giant tracklist dominates composing and hides recipes; separating the Composer/Lyrics canvas, interactive Provenance Graph, and Mixer (clean Channel Strips + horizontal WebAudio/DSP FX Rack) directly solves DAW 1.0's UX failures.
- **Spec:** `specs/003-studio-ui-and-mixer-fx.md` *(to write before coding)*
- **Postcondition:** Browser UI runs over `core/` with zero-loss debounced auto-save, Undo/Redo, 1-click recipe inspection/forking, and live WebAudio Channel Strip (`HPF/EQ -> Comp -> Room` + master LUFS).

### WRK-005: [Modal — Month 2] Finnish Forced Alignment + Stage 5 Distillation Dataset
- **Because:** Training a lightweight ~80M SVS model requires phoneme-level timestamps and clean Finnish singing pairs; we already hold 6,920 high-bandwidth Finnish clips + 48 kHz GTSinger on Modal volume `daw-instrument-vol`.
- **Postcondition:** Modular Modal scripts (`engine/training/`) align `/vol/finnish_vocal_hq` to IPA + F0 and optionally generate 500–1,500 CER<2% / `oct_fold`>0.90 distilled 48 kHz Finnish singing clips on `daw-instrument-vol`.

### WRK-006: [Modal — Month 2] Lightweight Finnish Flow-Matching SVS (~50–100M) + Zero-Shot SVC
- **Because:** ACE-Step 4B XL takes 15–25 s/clip and still guesses syllable alignment implicitly; a dedicated ~80M IPA+F0 SVS + ~100M SVC renders deterministic Finnish singing in ~0.5–2 s with consistent artist timbre across a full album.
- **Postcondition:** Local offline SVS+SVC engine passes Finnish singing CER `< 3%`, pitch fidelity `> 0.92`, `< 3 s` render latency on local Arc XPU/CPU, and ear-check on `piano.daw` + *Katkarapukonsertto* stress test.

### WRK-007: [Modal — Month 2+] Lightweight Stem Synth (~150–400M / DDSP + Neural Re-Amp) & Context Conditioning
- **Because:** Replacing 2B/4B full-song models for individual dry instruments (URMP + GuitarSet) slashes VRAM from ~16 GB to `< 4 GB` and enables lightweight cross-element groove/harmony context conditioning.
- **Postcondition:** Single-instrument stem engine renders piano/bass/strings/guitar in `< 3 s` with chroma fidelity `> 0.90` and fits concurrently in memory alongside SVS.

## Done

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
