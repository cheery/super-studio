# Engineering Journal (`JOURNAL.md`)

> Rolling newest-first handoff log (`<= 10` entries, enforced by `tools/gate.py`). Settled decisions (`DEC-NNN`) include `Why:`, `Rejected:`, and `Reversibility:`. Never duplicate `git log`.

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
