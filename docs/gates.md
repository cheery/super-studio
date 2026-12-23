# Mechanical Gates, Advisory Lamps & Declared Blind Spots (`docs/gates.md`)

> *"A metric without a declared blind spot silently turns into a lie."* — `~/lean/LEAN.md`

Run all gates in `< 500 ms` (zero external dependencies; hard latency budget `< 1000 ms`):
```bash
python3 tools/gate.py
python3 tools/gate.py --explain
python3 tools/gate.py --self-test
```

## Hard Pre-Commit Gates (Fail-Closed)

| Gate ID | What It Mechanically Sees | What It CANNOT See (Declared Blind Spot) |
|---|---|---|
| `G00-latency-budget` | Entire structural gate run finishes in `< 1000 ms`. | Cannot catch slow test suites (`pytest`) or runtime audio/UI latency regressions. |
| `G01-agents-budget` | `AGENTS.md` exists, stays `<= 75` lines, and includes `## Map`, `## Commands`, `## Traps`. | Cannot verify listed commands still pass, obsolete traps were retired, or new traps were captured (requires periodic 5S audit). |
| `G02-markdown-links` | Every relative Markdown link (`[label](path#anchor)`) outside fenced blocks resolves to an existing file (and heading anchor when `#anchor` is present). | Cannot detect semantic drift when a linked file exists but contradicts the prose, nor unreferenced orphan files. |
| `G03-work-wip-schema` | `WORK.md` has `<= 1` active card in `## Now`, unique `WRK-NNN` IDs, and non-empty `Because:` + `Postcondition:` on active cards. | Cannot tell whether `Because:` states a real problem vs. a disguised solution, or whether `Postcondition:` was honestly verified before moving to `Done`. |
| `G04-bugs-schema` | `BUGS.md` has unique `BUG-NNN` IDs, rejects missing or unrecognized `Status:` values (fail-closed: `open`, `fixed`, or `fixed (YYYY-MM-DD)`), and blocks any fixed entry lacking substantive `Root cause:` and `Verification:`. | Cannot catch defects patched silently without logging, or prove a cited regression test actually fails when the fix is reverted. |
| `G05-journal-kaizen` | `JOURNAL.md` entries are newest-first, `<= 10` rolling entries, contain all 3 Kaizen fields (`Learned`, `Mistakes & mechanism`, `Next`), and `DECISIONS.md` (plus any inline `DEC-NNN`) has unique IDs with both `Why:` and `Rejected:`. | Cannot detect empty `none` rationalizations hiding real mistakes or guarantee reflection changed future engineering behavior. |
| `G06-core-boundary` | Python AST of all files under `core/` contains zero imports from `ui`, `torch`, `torchaudio`, `acestep`, `peft`, `daw_core`, or `daw_instrument`. | Cannot detect dynamic `importlib` indirection or slow `O(N^2)` runtime regressions inside pure-Python `core/` logic. |
| `G07-gate-honesty` | Every registered gate in `tools/gate.py` declares a non-trivial `does_not_see` string (`>= 25` chars) and matches an entry in `docs/gates.md`. | Cannot guarantee the blind-spot text stays exhaustive as new subsystems and failure modes appear. |

## Non-Blocking Advisory Lamps

| Lamp ID | What It Warns On | What It CANNOT See |
|---|---|---|
| `L01-cold-start-size` | Cold-start ledgers (`WORK.md`, `BUGS.md`, `JOURNAL.md`, `DECISIONS.md`) exceeding `40 KB` (triggering archive hygiene before `~46 KB` tool read truncation). | Measures raw byte size only, not information density or relevance. |
| `L02-vertical-file-size` | Tracked source files under `core/`, `engine/`, `ui/` exceeding `2,000` lines (surfacing vertical monoliths like `ui/gesso_app.py` for modular extraction without blocking commits). | Measures line count only, not cohesion or clean modular seams. |

## Domain Oracles Outside `tools/gate.py`

1. **Offline Test Suite & Frozen Golden Fixtures (`pytest -q tests`):** Verifies `core/` DAG hashing, `stale` propagation, Undo/Redo, procedural algebra, notation, rhythm grid, Note Shells, native C audio ramps, WASM synth/FX workers, headless Gesso UI workflows, and frozen `v1` project compatibility hashes (`tests/fixtures/projects/`). *Blind spot:* short synthetic fixtures miss duration/scale-dependent runtime issues.
2. **Headless Vulkan PNG Visual Inspection (`gesso_watch --headless-driver`):** Mandatory pixel-level visual inspection of rendered UI views after layout/drawing changes to catch overlaps, clipping, HiDPI scaling errors, and missing-glyph tofu boxes.
3. **Real-Song Dogfooding & Multi-Speaker Ear-Checks:** Mandatory full-length project runs (`tools/bundle_project.py --check-all`, real 10–12 channel tracks, live ALSA/PipeWire playback, and both monitor & laptop-speaker listening) before declaring musical or audio-engine milestones done.
