# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, enforced by `tools/gate.py`). Settled decisions (`DEC-NNN`) include `Why:`, `Rejected:`, and `Reversibility:`. Never duplicate `git log`.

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
