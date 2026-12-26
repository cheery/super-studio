# Super Studio — Project Charter (`CHARTER.md`)

> **Origin:** Distilled from `~/daw` v1 after shipping the 9-track Finnish album *Kaikukone — Autonominen Kaaos* with the ACE-Step 1.5 XL Stage 5 Dual-LoRA Super-Instrument.  
> **Maturity Level:** Lean Level 2 (Multi-Session / Feature Build with `DECISIONS.md` split & `docs/archive/`), derived from `~/lean/LEAN.md`.

---

## 1. Mission & Core Vision

Build a **Provenance-First, Element-Centric AI Music Studio** paired with a **lightweight, modular Super-Instrument 2.0 audio engine** where a human creator without studio vocal chops can compose, iterate, mix, and publish expressive music (especially crystal-clear Finnish vocals) in seconds rather than fighting a 1970s tape-recorder UI or a 4B-parameter monolith.

Two cleanly separated pillars live in one cohesive repo:
1. **Provenance-First Studio (`core/` + `ui/`):** The fundamental unit is NOT "Track 4, Clip 2, Take 7", but live, reusable, auto-saved nodes in a **Provenance DAG** (`phrase`, `voice`, `realization`, `score`, `track`, `mix_board`, `fx_chain`, `curve`, `text`), edited through our **Native Vulkan Gesso Desktop Studio** (`python3 -m ui --gesso`, plus legacy web server):
   - **Revolver Kind Editors** (`Phrase` Piano Roll / Step Sequencer / Sheet Music Score + Phrase Mask + Moldable Rhythm Grid + Note Shells, `Voice` & Parametric Designer, `Take`, Multi-Stave `Score` Partituuri, `Track` Timeline with Loop & Markers, `Mixer` Console + Bottom Horizontal WASM FX Rack, `Curve` Automation)
   - **`ƒ Lab` Motif Board** *(focused procedural phrase algebra workbench with live DAG links, cut tool, stackable FX, and Chords/Euclidean/Follow-Chords editors)*
   - **Provenance & Local Lineage Graph** *(inspect, edit, fork, recompute stale takes in place, and export self-contained bundles)*
2. **Super-Instrument 2.0 (`engine/`):** Specialized, **10–60× lighter, near-realtime** local neural & physical-modeling instruments running under `2.5 GB` VRAM (or pure CPU/WASM):
   - **Finnish SVS v3 (`78.9M` + `9.4M` Flow Expression + continuous loudness/effort/breathiness + multi-singer Choir Ensemble)** taking explicit Finnish IPA phonemes + 100 Hz F0 + Note Shells + zero-shot vocal cloning.
   - **Stem Synth v2 (`58.9M`)** rendering 13 dry polyphonic studio instruments (incl. neural drums, MPE pitch bend, and band-context conditioning), **Gesture Controller v1 (`5.75M`)**, **Streaming MIDI-to-Score v1 (`6.11M`)**, and the **Sampler & Transient Slicer (`sampler_v1`)**.
   - **Portable Gestate WASM Synth & Audio FX Cartridges** (`29` physical-modeling instruments + `14` stereo DSP FX cartridges running sandboxed via V8 WebAssembly) paired with a **zero-GIL native C ALSA/PipeWire live audio engine** and built-in **1080p YouTube video + bit-exact 48 kHz audio recorder** (with legacy ACE-Step 1.5 compatibility retained).

---

## 2. Explicit Non-Goals (Scope Guardrails)

- **Not a bloated 1990s tape-recorder DAW clone:** Never sacrifice clean provenance-first ergonomics or zero-GIL stability for 500 tiny channel knobs or unsandboxed in-process binary plugins. Optional live MIDI/audio capture (`WRK-029`, `WRK-054`) and optional out-of-process plugin workers (`WRK-048` / `SPEC-040`) must stay strictly isolated, non-intrusive, and provenance-first.
- **Not a prompt-to-whole-song black box:** The human stays in control of melodies, chords, lyrics, structure, and mix balance.
- **No backward-compatibility drag with `~/daw` v1 `project.json`:** `~/daw` remains intact as the working v1 archive. Super Studio projects (`studio.json` `v1+`) carry explicit schema migrations and frozen golden fixtures (`SPEC-042`).
- **No premature Level 3 swarm ceremony:** Stay sequential (`WIP = 1`) until real parallel agent waves justify a DAG board.

---

## 3. The Four Founding Questions (from `LEAN.md`)

| # | Founding Question | Answer for `super-studio` |
|---|---|---|
| **Q1** | **Most expensive silent failure?** | (1) **Silent musical/audio degradation** (green tests while Finnish vocals smear syllables, C limiters clip on cliffs, live vs. offline FX/fades diverge, or WASM feedback hits denormal stalls). (2) **Silent state/data loss or schema drift** (UI losing edits, stale recomputes dropping parameters/tails, or older `studio.json` projects breaking). (3) **`core/` coupling to `ui/` or GPU `engine/`** breaking fast offline testing. |
| **Q2** | **Fastest mechanical oracle?** | (1) `< 500 ms` fail-closed stdlib `tools/gate.py` in `.githooks/pre-commit` enforcing map budget, links, schemas (`WORK`/`BUGS`/`DECISIONS`/`JOURNAL`), `core/` AST boundary, advisory lamps (`L01`/`L02`), and 10-mutation `--self-test`. (2) Offline `pytest` suite (`240+` tests incl. frozen `v1` golden project fixtures & native C audio ramp checks). (3) **Headless Vulkan PNG inspection + real-song multi-speaker ear-checks**. |
| **Q3** | **Natural disjoint seams?** | `core/` (pure stdlib DAG, procedural algebra, notation, rhythm grid, shells), `engine/` (neural SVS/Stem/Gesture, WASM synth/FX, C live audio, mixer DSP, recorder, bundler), `ui/` (Gesso desktop studio, CommandBus, server, drawing modules). |
| **Q4** | **What persists vs. rolls off?** | Crisp `< 40 KB` root ledgers (`AGENTS.md <= 75L`, `CHARTER.md`, `WORK.md`, `BUGS.md`, `DECISIONS.md`, newest-first rolling `JOURNAL.md <= 10`) + `specs/` for shared seams; older `Done`/`Fixed`/`DEC` history archives cleanly under `docs/archive/`. |

---

## 4. Human-AI Authority Boundary

- **AI executes autonomously:** Specs with worked examples, `core/`/`engine/`/`ui/` implementation within approved specs, running `tools/gate.py` and `pytest`, headless PNG/audio verification, opening `BUG-NNN`, proposing `DEC-NNN`, and pulling Andon when blocked or contradictory.
- **Human owns the irreplaceable 5%:** Creative/musical direction, approving irreversible architectural forks (`CHARTER.md`, `specs/`, `DECISIONS.md`), launching paid GPU training on Modal.com, and final ear/UX judgment.

---

## 5. Metric & Automation Blind Spots

- **Pitch fidelity (`oct_fold`) and Chroma cosine** cannot detect robotic timbre, harsh transients, unnatural breathing, or awkward phrasing.
- **Finnish Whisper CER** measures intelligibility only — it cannot judge emotional delivery, musicality, or comedic timing.
- **Short synthetic unit tests & `tools/gate.py`** cannot expose scale/duration-dependent bugs (x86 subnormal stalls on 150 s sparse tracks, limiter cliffs on hot full-band mixes, 12-channel startup freezes, `1.75×` HiDPI video scaling, or laptop-speaker upper-bass masking) — real-song dogfooding, headless PNG inspection, and multi-speaker ear-checks remain mandatory.
