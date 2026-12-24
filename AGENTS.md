# Super Studio — Agent Entry Map

> Cold-start rule: read `AGENTS.md`, `WORK.md`, `BUGS.md`, and the top entry of `JOURNAL.md` before changing anything. Keep this file `<= 75` lines (enforced by `tools/gate.py`).

## Map

- `CHARTER.md` — Purpose, goals, explicit non-goals, founding answers, and blind spots.
- `WORK.md` — WIP-1 queue (`Now` <= 1 card; `Next` roadmap; recent `Done` + `docs/archive/`).
- `BUGS.md` — Numbered defect ledger (`BUG-NNN` opened before any fix; older bugs in `docs/archive/`).
- `DECISIONS.md` — Timeless settled decisions (`DEC-NNN` with `Why:` + `Rejected:`; early archive in `docs/archive/`).
- `JOURNAL.md` — Newest-first rolling handoff (`<= 10` entries, `< 40 KB`) + 3-question Kaizen.
- `specs/` — Pre-code contracts for shared seams with worked `POS`/`NEG` examples.
- `docs/gates.md` — Mechanical gates, advisory lamps, and declared blind spots.
- `docs/learning/` — Musician learning library (creative autonomy, subtractive arrangement, B-sections; source `.pdf`s stay gitignored).
- `core/` — Pure stdlib Provenance DAG (`graph`, `kinds`, `procedural`, `arrange`, `notation`, `rhythm_grid`, `shells`).
- `engine/` — Super-Instrument 2.0 (`runner*`, `SVS 2.0`, `Stem Synth v1`, `GestureController v1`, Gestate WASM Synth/FX, native C ALSA/PipeWire live audio, 1080p recorder, bundler).
- `ui/` — Native Vulkan Gesso desktop studio (`gesso_app.py` + `ui/gesso/`, `commands.py` + `ui/cmd/`, `server.py` + `http_server.py`, `notation_draw.py`, `phrase_lab_draw.py`) + legacy web UI (`static/`).
- `tools/` — Sub-second fail-closed `gate.py` (`.githooks/pre-commit`), `studio_info.py` (catalog & vertical harmony inspector), `bundle_project.py`, `record_youtube_demo.py`, and reproducible song scripts (`tools/songs/`).

## Commands

```bash
# 1. Structural gates (< 500 ms), blind spots & mutation self-test
python3 tools/gate.py && python3 tools/gate.py --explain
python3 tools/gate.py --self-test

# 2. Fast offline unit & golden-fixture test suite
pytest -q tests

# 3. Launch Native Vulkan Gesso Desktop Studio
python3 -m ui --project ~/super-studio-projects/default --gesso
```

## Architectural Invariants

1. **Headless Pure Core**: `core/` MUST NEVER import `ui/`, `torch`, `acestep`, or `peft` (enforced by `G06-core-boundary`). All graph/provenance/notation/procedural logic stays offline-testable.
2. **Provenance First, Never a Debug Afterthought**: Every audio `Realization` is derived from an explicit immutable recipe (`Phrase + SongMap + Voice + Engine + Seed`); lyrics, titles, notes, and captions live on canonical nodes.
3. **Zero Silent Data Loss**: Every user edit auto-persists to canonical state with Undo/Redo; UI focus/panel clicks or external hot-reloads must never discard unsaved state.
4. **Audio/Ear & Visual Verification Mandatory**: Automated metrics (`oct_fold`, `CER`, `LUFS`) and unit tests are proxies only — always inspect rendered PNGs and ear-check generated audio on real projects.

## Working Contract

1. **WIP = 1**: At most one active card in `WORK.md` `## Now`.
2. **Spec before code at shared seams**: Write `specs/NNN-slug.md` with worked `POS`/`NEG` examples before coding multi-module seams.
3. **Fault ID before fix**: Open `BUG-NNN` in `BUGS.md` before fixing; fill `Root cause:` + `Verification:` before marking `fixed (YYYY-MM-DD)`.
4. **Close every session cleanly**: Record settled `DEC-NNN` (`Why:` + `Rejected:`) in `DECISIONS.md`, log 3-question Kaizen in `JOURNAL.md`, and run a 5-minute 5S audit every ~10 sessions / ~25–30 commits.

## Traps

- **T01 — Gesso Wheel Regions & 1-Arg Click Closures**: Always pass `capture_wheel=True` on scrollable hit regions (`BUG-052`); never bind loop indices via 2-arg default lambdas in `nb.on_click` (Gesso passes `(ctx, event_dict)` to 2-arg handlers — `BUG-051`).
- **T02 — Zero Missing-Glyph Tofu Boxes**: Linux DejaVuSans lacks Unicode musical glyphs (`𝄞`/`𝄢`) and color emoji (`🔁`); draw vector paths or crisp geometric symbols (`↻`, `♬`, `ƒ`) and verify with headless PNG renders (`DEC-050`, `DEC-065`).
- **T03 — Live vs. Offline Audio & C DSP Continuity**: Verify `C¹` smoothness at limiter knees (`BUG-055`), inject anti-denormal dither (`±1e-24`) in feedback delays/biquads (`BUG-038`, `BUG-054`), and keep live clip-edge micro-fades & FX identical to offline bounce (`BUG-030`, `BUG-055`).
- **T04 — HiDPI Logical Viewport**: Always log/render `self._logical_viewport()` (never physical framebuffer pixels) in Gesso coordinates and built-in video recording (`BUG-048`).
- **T05 — Finnish Vocals & Hardware Limits**: Keep Finnish vocal training `>= 22–48 kHz` (`daw-instrument-vol`), align syllables 1:1 with guide notes, and never run concurrent heavy GPU/XPU renders on the single 28 GB Intel Arc XPU.
