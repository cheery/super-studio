# Super Studio — Project Charter (`CHARTER.md`)

> **Origin:** Distilled from `~/daw` v1 after shipping the 9-track Finnish album *Kaikukone — Autonominen Kaaos* with the ACE-Step 1.5 XL Stage 5 Dual-LoRA Super-Instrument.  
> **Maturity Level:** Lean Level 2 (Multi-Session / Feature Build), derived from `~/lean/LEAN.md`.

---

## 1. Mission & Core Vision

Build a **Provenance-First, Element-Centric AI Music Studio** paired with a **lightweight, modular Super-Instrument 2.0 audio engine** where a human creator without studio vocal chops can compose, iterate, mix, and publish expressive music (especially crystal-clear Finnish vocals) in seconds rather than fighting a 1970s tape-recorder UI or a 4B-parameter monolith.

Two cleanly separated pillars live in one cohesive repo:
1. **Provenance-First Studio (`core/` + `ui/`):** The fundamental unit is NOT "Track 4, Clip 2, Take 7", but live, reusable, auto-saved nodes in a **Provenance DAG** (`SongMap`, `Phrase + Syllables`, `Voice/Profile`, `Realization`, `MixChain`), viewed through three focused lenses:
   - **Composer & Lyrics Canvas** *(primary view — no giant tracklist in the way)*
   - **Provenance & Recipe Graph** *(inspect, edit, fork, A/B compare, batch-upgrade to new models)*
   - **Arrangement & Mixer** *(vertical clean Channel Strips + one horizontal bottom FX Rack)*
2. **Super-Instrument 2.0 (`engine/`):** Replace the single heavy 4B full-song diffusion model with specialized, **10–50× lighter, near-realtime** neural instruments:
   - **Finnish SVS (~50–100M)** taking explicit Finnish IPA phonemes + F0/notes → zero stuttering, ~0.5–2 s render.
   - **Zero-Shot SVC (~50–150M)** for consistent artist timbre & vocal personas across an entire album.
   - **Lightweight Stem Synth (~150–400M / DDSP+reamp)** for individual dry instruments, plus clean compatibility with our existing **ACE-Step 1.5 Stage 5 Dual-LoRA** and **2B Turbo** weights on Day 1.

---

## 2. Explicit Non-Goals (Scope Guardrails)

- **Not a clone of Ableton/Reaper/Logic:** Do not rebuild a massive 1990s timeline DAW full of 500 tiny channel knobs, MIDI hardware routing, or VST3 plugin hosting.
- **Not a prompt-to-whole-song black box:** The human stays in control of melodies, chords, lyrics, structure, and mix balance.
- **No backward-compatibility drag with `~/daw` v1 `project.json`:** `~/daw` remains intact as the working v1 archive. Optional one-way importers are fine; never bend `core/` schemas around v1's `Track -> Clip -> Take` compromises.
- **No premature Level 3 swarm ceremony:** Stay sequential (`WIP = 1`) until real parallel agent waves justify a DAG board.

---

## 3. The Four Founding Questions (from `LEAN.md`)

| # | Founding Question | Answer for `super-studio` |
|---|---|---|
| **Q1** | **Most expensive silent failure?** | (1) **Silent musical/vocal degradation** (green tests while Finnish vocals stutter, drop syllables, drift off-key, or use wrong model/tag). (2) **Silent state/data loss or provenance drift** (UI losing unsaved notes on click, or lyrics hiding outside canonical nodes). (3) **`core/` coupling to `ui/` or GPU `engine/`** breaking `< 1 s` offline testing. |
| **Q2** | **Fastest mechanical oracle?** | (1) `< 150 ms` stdlib `tools/gate.py` in `.githooks/pre-commit` enforcing map budget, links, schemas, `core/` import boundary, and `--self-test` mutation proof. (2) `< 2 s` offline `pytest` suite (`core/` DAG invariants + `engine/` guide synth, pitch/chroma/CER eval, Finnish syllabifier). (3) **Human ear-check** on real rendered audio. |
| **Q3** | **Natural disjoint seams?** | `core/` (pure Python DAG & serialization), `engine/` (audio synthesis, eval, SVS/SVC/ACE-Step adapters, modular Modal trainers), `ui/` (3-lens studio frontend & API server). |
| **Q4** | **What persists vs. rolls off?** | Flat Level 2 root (`AGENTS.md <= 75L`, `CHARTER.md`, `WORK.md`, `BUGS.md`, newest-first rolling `JOURNAL.md <= 10` with `DEC-NNN` + `Why:` + `Rejected:`) + `specs/` for shared seams. Old transcripts and graduated traps roll off. |

---

## 4. Human-AI Authority Boundary

- **AI executes autonomously:** Specs with worked examples, `core/`/`engine/`/`ui/` implementation within approved specs, running `tools/gate.py` and `pytest`, opening `BUG-NNN`, proposing `DEC-NNN`, and pulling Andon when blocked or contradictory.
- **Human owns the irreplaceable 5%:** Creative/musical direction, approving irreversible architectural forks (`CHARTER.md`, `specs/`, `DEC-NNN`), launching paid GPU training on Modal.com, and final ear/UX judgment.

---

## 5. Metric & Automation Blind Spots

- **Pitch fidelity (`oct_fold`) and Chroma cosine** cannot detect robotic timbre, harsh transients, unnatural breathing, or awkward phrasing.
- **Finnish Whisper CER** measures intelligibility only — it cannot judge emotional delivery, musicality, or comedic timing.
- **Headless unit tests & `tools/gate.py`** cannot detect browser click-feel, visual layout clipping, audio buffer glitches, or creative friction — real interactive sessions and ear-checks remain mandatory.
