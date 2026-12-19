# Mechanical Gates & Declared Blind Spots (`docs/gates.md`)

> *"A metric without a declared blind spot silently turns into a lie."* — `~/lean/LEAN.md`

Run all gates in `< 150 ms` (zero external dependencies):
```bash
python3 tools/gate.py
python3 tools/gate.py --explain
python3 tools/gate.py --self-test
```

| Gate ID | What It Mechanically Sees | What It CANNOT See (Declared Blind Spot) |
|---|---|---|
| `G01-agents-budget` | `AGENTS.md` exists, stays `<= 75` lines, and includes `## Map`, `## Commands`, `## Traps`. | Cannot verify listed commands still pass, obsolete traps were retired, or new traps were captured. |
| `G02-markdown-links` | Every relative Markdown link (`[label](path#anchor)`) outside fenced blocks resolves to an existing file (and heading anchor when `#anchor` is present). | Cannot detect semantic drift when a linked file exists but contradicts the prose, nor unreferenced orphan files. |
| `G03-work-wip-schema` | `WORK.md` has `<= 1` active card in `## Now`, unique `WRK-NNN` IDs, and non-empty `Because:` + `Postcondition:` on active cards. | Cannot tell whether `Because:` states a real problem vs. a disguised solution, or whether `Postcondition:` was honestly verified before moving to `Done`. |
| `G04-bugs-schema` | `BUGS.md` has unique `BUG-NNN` IDs and blocks `Status: fixed` entries lacking non-placeholder `Root cause:` and `Verification:`. | Cannot catch defects patched silently without logging, or prove a cited regression test actually fails when the fix is reverted. |
| `G05-journal-kaizen` | `JOURNAL.md` entries are newest-first, `<= 10` rolling entries, contain all 3 Kaizen fields (`Learned`, `Mistakes & mechanism`, `Next`), and every `DEC-NNN` includes `Why:` and `Rejected:`. | Cannot detect empty `none` rationalizations hiding real mistakes or guarantee reflection changed future engineering behavior. |
| `G06-core-boundary` | Python files under `core/` contain zero imports from `ui`, `torch`, `torchaudio`, `acestep`, `peft`, `daw_core`, or `daw_instrument`. | Cannot detect dynamic `importlib` tricks or slow O(N^2) runtime regressions inside pure-Python `core/` logic. |
| `G07-gate-honesty` | Every registered gate in `tools/gate.py` declares a non-trivial `does_not_see` string (`>= 25` chars) and matches an entry in `docs/gates.md`. | Cannot guarantee the blind-spot text is exhaustive as new subsystems and failure modes appear. |

## Domain Oracles Outside `tools/gate.py`

1. **Offline Test Suite (`pytest -q tests`):** Verifies `core/` DAG hashing, `stale` propagation, Undo/Redo, Finnish syllabification/IPA, and `engine/` guide/eval math. *Blind spot:* cannot judge audio realism or UI ergonomics.
2. **Audio Ear-Check & Spectral Inspection:** Mandatory human/audio review of real rendered stems and masters before shipping songs or new models.
3. **Interactive Browser Smoke Check:** Mandatory real click/drag/play test of `ui/` to verify zero-loss auto-save, visual legibility, and WebAudio latency.
