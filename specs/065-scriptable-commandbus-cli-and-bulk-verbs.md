# SPEC-065 — Scriptable `CommandBus` Batch Runner & Bulk Song-Authoring Ergonomics (`.ss` CLI + `phrase.set_notes` + `track.add_curve` + Transactions)

> Status: **Active** (`WRK-075`)
> Seam: `ui/cmd/bulk_authoring.py`, `ui/cmd/__init__.py`, `ui/cmd/shared.py`, `ui/commands.py`, `ui/cli.py`

## 1. Problem & Goal

Composing or editing full songs programmatically (for both power users and LLM assistants) currently bypasses `CommandBus` with ad-hoc Python scripts manipulating `StudioApp` directly, because:
1. Adding 60 notes or a 10-point automation curve via individual `note.add` / `curve.add_point` calls is noisy and produces dozens of Undo steps.
2. `CommandBus` has no atomic multi-command transaction boundary (`tx.begin` / `tx.commit` / `tx.rollback`) to guarantee all-or-nothing song edits collapsible to 1 Undo step.
3. There is no headless CLI runner (`python3 -m ui.cli run <script.ss>`) executing `.ss` scripts with `--atomic`, `--dry-run`, `--json`, and canonical `--emit-transcript` output.

`SPEC-065` brings full first-class scriptable song authoring onto the exact same fail-closed `CommandBus`, validation, canonical transcript, and Undo/Redo stack as the Gesso desktop UI.

## 2. Bulk Verbs, Transactions & Script Execution

### 2.1 Bulk Verbs (`ui/cmd/bulk_authoring.py`)
- **`phrase.set_notes <phrase_id> notes='<json>' [clear=true|false] [bars=<float>] [time_sig=<num/den>]`**:
  - Replaces (`clear=true`, default) or appends (`clear=false`) notes on an editable `phrase` in 1 atomic Undo step.
  - Accepts full canonical dicts (`start_beat`, `dur_beats`, `pitch`, `velocity`, `syllable`, `shells`) as well as concise authoring aliases (`b`, `d`, `p`, `v`, `s`).
  - Validates strictly via `core/kinds.py` normalizer (fail-closed on bad pitch/velocity/dur/start_beat or derived/immutable phrase).
  - Emits canonical replayable `phrase.set_notes <pid> notes='[...]'` line.
- **`track.add_curve <track_id> channel=<key> param=<param> beat=<f> dur=<f> points='<json>' [lane=<lane_id>] [label=<str>]`**:
  - Creates a canonical multi-point `curve` node and binds it onto `track.automations` in 1 atomic Undo step (rolling back the newly created curve if `track` validation fails, e.g. `OverlappingAutomationError`!).
  - Supports arbitrary `points='[{"beat":0,"value":-6,"interp":"linear"}, ...]'` (or concise `[[0, -6], [4, 0]]` pairs / `from=... to=...` fallback).
  - Emits canonical replayable `track.add_curve ... points='[...]'`.
- **`curve.set_points <curve_id> points='<json>'`**:
  - Bulk replaces all breakpoints on an editable `curve` node in 1 atomic Undo step (fail-closed on empty/non-finite/non-curve targets).

### 2.2 Atomic Multi-Command Transactions (`CommandBus`)
- **`tx.begin [label=<str>]`**: Captures exact graph snapshot (`_nodes`, `_tags`, `_counter`, `_undo_stack`, `_redo_stack`, `_undo_labels`, `_redo_labels`) and marks transaction open (nested `tx.begin` fails closed).
- **`tx.commit`**: Collapses all graph undo snapshots recorded since `tx.begin` into **1 single Undo step** (with the transaction label), saves `studio.json` cleanly, and closes the transaction.
- **`tx.rollback`**: Restores the exact pre-`tx.begin` graph snapshot and Undo/Redo stacks, saves cleanly, and closes the transaction with zero partial mutations.

### 2.3 Script Batch Execution (`CommandBus.execute_script`)
- Supports:
  - Blank lines & `#` comments
  - Trailing `\` line continuations (so multi-line `notes='...'` JSON stays human-readable)
  - Optional variable capture inside scripts: `let <var> <command...>` binds `<var>` to the created/returned node ID (`res.data["node"]["id"]`, `"clip_id"`, `"curve_id"`, etc.) and expands `$<var>` / `${<var>}` in subsequent lines (while recording fully resolved canonical IDs in `CommandBus.transcript` for standalone replay!)
  - `atomic=True`: wraps the entire batch in an implicit transaction; any failing line triggers immediate rollback (`rolled_back=True`) leaving `studio.json` completely untouched!
  - `dry_run=True`: validates & executes every line against the real `CommandBus` and always rolls back at the end without mutating disk!

### 2.4 Headless CLI (`python3 -m ui.cli`)
- `python3 -m ui.cli run <script.ss|-> --project <dir> [--atomic] [--dry-run] [--continue-on-error] [--json] [--emit-transcript <out.ss>]`
- `python3 -m ui.cli exec "<cmd>" --project <dir> [--json]`
- `python3 -m ui.cli check <script.ss> --project <dir> [--json]` (equivalent to `run --atomic --dry-run`)
- Exit code `0` on full success, `1` on command/parse failure, `2` on invalid CLI arguments / missing file.

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Bulk `phrase.set_notes` & `track.add_curve` with 1-Step Undo
- Running `phrase.set_notes phrase_piano notes='[{"b":0,"d":1,"p":60,"v":100},{"b":1,"d":1,"p":64,"v":104}]' bars=2` replaces all notes and sets `length_bars=2` in 1 Undo step (`history.undo` restores the original starter phrase completely).
- Running `track.add_curve track_song channel=master param=bpm beat=0 dur=8 points='[[0,95],[4,130],[8,110]]'` creates a 3-point Tempo Map curve attached to `track_song` in 1 Undo step (`history.undo` removes both the automation entry and the curve node cleanly).

### `POS-02`: Atomic `tx.begin` / `tx.commit` & Single-Step Undo + Canonical `.ss` Round-Trip Replay
- Executing a multi-command `.ss` script using `let`, `phrase.create`, `phrase.set_notes`, `voice.create`, `track.add_clip`, and `track.add_curve` inside `tx.begin` / `tx.commit` succeeds and collapses all mutations into 1 Undo step.
- Exporting `bus.export_transcript()` and replaying it via `python3 -m ui.cli run <out.ss> --project <fresh_dir> --atomic` reproduces an identical `ProvenanceGraph` (matching node kinds, payloads, notes, and curves).

### `POS-03`: CLI `run`, `check` (`--dry-run`), `exec`, and `--json`
- `python3 -m ui.cli check song.ss --project <dir>` validates every command and exits `0` while leaving `studio.json` byte-for-byte unchanged on disk.
- `python3 -m ui.cli run song.ss --project <dir> --atomic --json --emit-transcript out.ss` executes cleanly, outputs valid JSON with `ok: true`, persists `studio.json`, and writes replayable `out.ss`.

### `NEG-01`: Atomic Rollback Leaves Zero Partial Mutations on Error
- Running an `--atomic` `.ss` script where line 1 creates a phrase, line 2 sets notes, and line 3 fails (`phrase.set_notes p1 notes='[{"b":0,"d":1,"p":999}]'` — out-of-range pitch `999`) returns exit code `1`, reports the exact failing line number and error, and leaves `studio.json` and graph node count 100% unchanged!

### `NEG-02`: Fail-Closed Validation on Malformed JSON / Nested Transactions / Derived Nodes
- `phrase.set_notes phrase_piano notes='{not json}'` fails closed with a clear JSON parse error.
- `tx.begin` while already in an open transaction fails closed (`Transaction already active`).
- `tx.commit` or `tx.rollback` without an open transaction fails closed.
- `track.add_curve` overlapping an existing automation on the same `(channel, param)` fails closed and leaves zero orphaned `curve` nodes behind.
