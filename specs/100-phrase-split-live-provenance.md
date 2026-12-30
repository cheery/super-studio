# SPEC-100: Live Provenance-DAG `phrase.split` Derivations & Live `ƒ SPLIT` FX Strip

- **Status:** Active (`WRK-114`)
- **Seams:** `core/graph.py`, `engine/runner_procedural.py`, `engine/runner_recompute.py`, `ui/cmd/variations.py`, `ui/cmd/procedural_lab.py`, `ui/gesso/proc_fx_editor.py`

## 1. Problem & Goal

`WRK-093` (`SPEC-085`) shipped Phrase Editor Scissors (`✂ Cut` / `phrase.split`), creating `Pt 1` and `Pt 2` via `g.create_node("phrase", ...)`. When splitting a derived/generated phrase (`phrase.chords`, `phrase.arpeggiate`, `phrase.euclidean`, `phrase.harmonize`, `phrase.arrange`, etc.) or any phrase kept intact (`keep_orig=True`), those split halves lost their `Derivation` origin (`origin=None`), severing DAG edges, automatic `STALE` / `↻ Sync` / CPU cascade updates when the parent recipe changes, and `↖ Source` navigation.

This spec makes non-destructive `phrase.split` a first-class live Provenance-DAG derivation (`phrase.split` via `derive_many` with `output_key="left"|"right"` and `params={"cut_beat": ...}`), matching `WRK-104`'s `take.split` pattern while keeping `WRK-093`'s rapid in-place editable workflow on unreferenced raw phrases intact.

## 2. Architecture & Contracts

### 2.1 `phrase.split` Command Contract (`ui/cmd/variations.py`)
- Signature: `phrase.split <phrase_id> beat=<float> [keep_orig=auto|true|false] [derived=auto|true|false]`
- Resolution rules:
  - `derived=true`: implies `keep_orig=True` (fail-closed if `keep_orig=false` was simultaneously passed) and creates live `Derivation` siblings via `g.derive_many(...)`.
  - `derived=auto` (default): `use_derived = keep_orig`.
    - Any derived/generated phrase (`not pnode.is_editable`) always resolves `keep_orig = True` -> `use_derived = True` (live `Derivation` siblings!).
    - Any raw phrase with downstream dependents (`has_downstream == True`) or explicit `keep_orig=true` also resolves `keep_orig = True` -> `use_derived = True`.
    - Unreferenced raw editable phrases (`keep_orig=False`) continue splitting in-place (`pid` updated to `left_p`, `right_node` created editable with `metadata={"split_from": pid, "split_beat": round(cut_beat, 4)}`) so `WRK-093`'s rapid "naps, naps, naps" + immediate note-editing workflow stays 100% preserved.
  - `derived=false`: forces detached raw `create_node` copies even when `keep_orig=True`.
- Atomic 1-step Undo: both `derive_many` siblings (or in-place update + right node) collapse into a single undo entry.
- Result `data` adds `"derived": bool(use_derived)`.

### 2.2 Recompute, Cascade & Graph Labeling
- `engine/runner_procedural.py::_eval_procedural_phrase_payload(..., output_key: str = "phrase")`:
  - Handles `command == "phrase.split"` by calling `core/phrase_split.py::split_phrase_payload(self._named_payload(src, graph), float(params.get("cut_beat", 4.0)))` and returning `left_p` when `output_key == "left"` else `right_p` (preserving `custom_name` if set).
  - All 3 call sites (`update_procedural_phrase`, `cascade_stale_procedural_phrases`, and `engine/runner_recompute.py::_recompute_single_stale`) pass `output_key=orig.output_key`.
  - During `cascade_stale_procedural_phrases()`, if an upstream phrase shrinks so a downstream `phrase.split`'s `cut_beat` is now out of bounds (`ValueError`), leave that downstream `phrase.split` honestly `STALE` rather than blocking the parent edit.
- `core/graph.py`: automatic display label for `phrase.split` (`<Source> (Pt 1)` / `<Source> (Pt 2)` when `output_key == "left"|"right"`).
- `ui/cmd/procedural_lab.py::phrase.edit_derivation`: parses `cut_beat` as `float` so live cut-point edits work cleanly in 1 Undo step (fail-closed if out of bounds).

### 2.3 Live `ƒ SPLIT` FX Strip (`ui/gesso/proc_fx_editor.py`)
- Registers `"phrase.split": ("ƒ SPLIT", 0x06B6D4)` in `_PROC_FX_BADGES`.
- Displays `ƒ SPLIT` badge, clickable `↖ <Parent>` jump button, `Cut −` / `Left|Right @ Xb` / `Cut +` live beat steppers (`±1.0` beat, or bar-aligned step), and amber `↻ Sync (Stale)` when stale.

## 3. Worked Examples (`POS` / `NEG`)

### `POS-01`: Splitting a Derived `phrase.arpeggiate` Preserves Live DAG Lineage, Cascade & `ƒ SPLIT` Strip
1. Create raw `Dm Triad` (4 bars) -> derive `P_arp` (`phrase.arpeggiate`, `pattern=up`, 4 bars = 16 beats).
2. Run `phrase.split P_arp beat=8` -> creates live derived `Pt 1` (`output_key="left"`) and `Pt 2` (`output_key="right"`), both with `origin.command == "phrase.split"`, `origin.inputs == {"phrase": (P_arp,)}`, `origin.params == {"cut_beat": 8.0}`, `derived == True`, in 1 Undo step.
3. Update `P_arp` via `phrase.edit_derivation P_arp pattern=down` -> both `Pt 1` and `Pt 2` automatically cascade-recompute to the `down` arpeggio pattern while staying fresh (`not g.is_stale(...)`)!
4. Edit upstream raw `Dm Triad` -> `P_arp`, `Pt 1`, `Pt 2` mark `STALE`; running `node.recompute Pt 2` topologically recomputes `P_arp` and `Pt 2` cleanly.
5. Open `Pt 2` in Phrase Editor -> `ƒ SPLIT` strip renders with `↖ Source` and live `Cut −`/`Cut +` steppers updating `cut_beat` in 1 Undo step.

### `POS-02`: Chained Split on Derived Split & Explicit `derived=true` on Raw Phrase
1. Splitting `Pt 2` again at beat 4 produces derived `Pt 2` / `Pt 3` linked to `Pt 2` (`Dm Triad -> P_arp -> Pt 2 -> Pt 3`).
2. Running `phrase.split P_raw beat=8 derived=true` on an unreferenced raw phrase keeps `P_raw` intact and derives live `left`/`right` nodes.

### `NEG-01`: Unreferenced Raw Phrase Stays Editable In-Place; Invalid `keep_orig=false derived=true` Fails Closed
1. Running `phrase.split P_raw beat=16` on an unreferenced raw phrase (`keep_orig=auto`, `derived=auto`) splits in-place (`kept_original == False`, `derived == False`), recording `split_from` metadata on `right_node` while keeping both halves editable.
2. Passing `keep_orig=false derived=true` or out-of-range `cut_beat` fails closed with zero graph mutation.
