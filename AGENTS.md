# Super Studio — Agent Entry Map

> Cold-start rule: read `AGENTS.md`, `WORK.md`, `BUGS.md`, and the top entry of `JOURNAL.md` before changing anything. Keep this file `<= 75` lines (enforced by `tools/gate.py`).

## Map

- `CHARTER.md` — Purpose, goals, explicit non-goals, founding answers, and blind spots.
- `WORK.md` — WIP-1 queue (`Now` <= 1 card; `Next` next-gen roadmap; `Done`).
- `BUGS.md` — Numbered defect ledger (`BUG-NNN` opened before any fix).
- `JOURNAL.md` — Newest-first rolling handoff (`<= 10`), `DEC-NNN` (`Why` + `Rejected`), Kaizen.
- `specs/` — Pre-code contracts for shared seams with worked examples.
- `docs/gates.md` — Mechanical gates paired with declared blind spots.
- `core/` — Pure Python Provenance-First DAG (`SongMap`, `Phrase`, `Voice`, `Realization`, `MixChain`).
- `engine/` — Super-Instrument 2.0 audio engine (guide synth, eval, Dual-LoRA, `registry.py`, `training/`).
- `ui/` — 3-lens studio UI (Composer/Lyrics, Provenance Graph, Mixer + Bottom FX Rack).
- `tools/gate.py` — Sub-second structural & boundary gate wired to `.githooks/pre-commit` (+ `tools/publish_loras.py`).

## Commands

```bash
# 1. Structural & boundary gates (< 150 ms) + blind spots + mutation self-test
python3 tools/gate.py && python3 tools/gate.py --explain
python3 tools/gate.py --self-test

# 2. Fast offline unit tests (< 2 s)
pytest -q tests
```

## Architectural Invariants

1. **Headless Pure Core**: `core/` MUST NEVER import `ui/`, `torch`, `acestep`, or `peft` (enforced by `G06-core-boundary`). All graph/provenance logic stays `< 1 s` offline-testable.
2. **Provenance First, Never a Debug Afterthought**: Every audio `Realization` is derived from an explicit immutable recipe (`Phrase + SongMap + Voice + Engine + Seed`); lyrics and captions live on canonical nodes, never hidden only in take logs.
3. **Zero Silent Data Loss**: Every user edit (note, syllable, lyric, mix param) auto-persists to canonical state with Undo/Redo; UI focus/panel clicks must never discard unsaved state.
4. **Audio/Ear Verification Mandatory**: Automated metrics (`oct_fold`, `CER`, `LUFS`) are proxies only — always listen to generated audio before declaring a musical milestone done.

## Working Contract

1. **WIP = 1**: At most one active card in `WORK.md` `## Now`.
2. **Spec before code at shared seams**: Write `specs/NNN-slug.md` with worked POS/NEG examples before coding multi-module seams (spike first only for unknown external GPU/model/OS physics).
3. **Fault ID before fix**: Open `BUG-NNN` in `BUGS.md` before fixing; fill `Root cause:` + `Verification:` before marking `fixed`.
4. **Close every session in `JOURNAL.md`**: Record settled `DEC-NNN` (`Why:` + `Rejected:`) and answer the 3 Kaizen questions (`Learned`, `Mistakes & mechanism`, `Next`).

## Traps (Harvested from `~/daw` v1 — Delete Once Enforced in Code)

- **T01 — Stage 5 Singing Tag**: Always use `[Chorus]` (not `[Verse]`) for sung Finnish in ACE-Step Stage 5 Dual-LoRA; `[Verse]` triggers 50% spoken delivery.
- **T02 — No 16 kHz Audio for Finnish Vocals**: Never train vocal models on 16 kHz FLEURS; keep >= 22–48 kHz (`daw-instrument-vol:/vol/finnish_vocal_hq` + `gtsinger`).
- **T03 — Separate Vocal vs. Instrument LoRAs**: Never default non-vocal instruments to vocal LoRAs; prefer instrument LoRAs or dedicated lightweight stem models.
- **T04 — Syllable-to-Note Alignment**: Diffusion vocal models stutter when syllables vastly outnumber guide notes; align syllables 1:1 (or use explicit IPA+F0 SVS).
- **T05 — Shared Modal Data Volume**: Preprocessed high-bandwidth Finnish (6,920 clips) + 48 kHz GTSinger + URMP/GuitarSet already live on Modal volume `daw-instrument-vol`.
- **T06 — Audio Rendering Hardware**: Local Intel Arc XPU (28 GB) fits only one 4B XL process at a time; never launch concurrent XPU renders.
