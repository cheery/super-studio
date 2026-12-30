# SPEC-106: Generalized DAG Child Splice (`node.splice`) & Clean Non-Replacing `Transpose ±12`

> Status: **Active** (`WRK-123`)  
> Modules: `core/graph.py` (`G06` pure stdlib), `ui/server_commands.py`, `ui/cmd/procedural_lab.py`, `ui/gesso/app_lifecycle.py`, `ui/gesso/handlers_mix.py`

## Problem

1. Right-clicking a `phrase` node in Gesso previously offered `Transpose -12 & Replace` and `Transpose +12 & Replace`, which hardcoded `replace_id=nid` and silently hijacked every downstream consumer (e.g., an Arpeggio or Track Take) instead of creating a clean derived branch like `Arpeggiate`, `Humanize`, and `Counterpoint`.
2. Conversely, when a musician *does* want to insert ("splice" / "chamber") an existing derived child or multi-hop chain `B` (e.g. `5/4 Xylo (Humanized)`, `7/4 Pad (-12st)`, or `7/4 Pad (Arp) (Humanized)`) inline between parent `A` and `A`'s external consumers (`A → ... → B → [external consumers of A]`), `Replace With…` excluded all descendants of `A` to avoid naive self-cycles, forcing manual clip/input rewiring.

## Contract

### 1. Pure-Stdlib Core (`core/graph.py`)

```python
def splice_derived_node(self, old_id: str, new_id: str) -> tuple[Node, int]:
```

- Validates:
  - Both `old_id` and `new_id` exist in `self` (`NodeNotFoundError` otherwise).
  - `old_id != new_id` and `old_node.kind == new_node.kind` (`PayloadValidationError` otherwise).
  - `old_id` is in `self.upstream(new_id, recursive=True, include_structural=True)` (`PayloadValidationError` if `new_id` is NOT a descendant of `old_id` — use `replace_node` for unrelated nodes).
- Computes exact cycle-safe path exclusion set:
  ```python
  chain_between = (
      self.downstream(old_id, recursive=True, include_structural=True)
      & self.upstream(new_id, recursive=True, include_structural=True)
  )
  exclude_ids = {new_id} | chain_between
  ```
- Rewires every **other** downstream node (structural payload refs, `Derivation.inputs`, `ThawOrigin`) and every named tag pointing at `old_id` to point at `new_id` via `self.replace_node(old_id, new_id, delete_old=False, exclude_ids=tuple(exclude_ids))` in **1 atomic Undo step**, leaving `old_id → ... → new_id` 100% intact and acyclic.
- Returns `(new_node, rewired_count)` where `rewired_count` counts distinct external nodes + tags actually rewired.

### 2. CommandBus (`ui/cmd/procedural_lab.py` & `ui/server_commands.py`)

- `node.splice <parent_id> <derived_id>`
  - Calls `c.splice_node(parent_id, {"new_id": derived_id})`, cascades fast CPU stale downstream phrases cleanly, keeps downstream audio `realization`s honestly `STALE` for 1-click `↻ Sync`, and records 1 atomic Undo step.
- `node.replace <old_id> <new_id> [delete_old=false] [splice=false]`
  - When `splice=true` (and `delete_old=false`), delegates to `splice_node`.

### 3. Gesso Right-Click NodeContextMenu (`ui/gesso/app_lifecycle.py` & `ui/gesso/handlers_mix.py`)

- Phrase actions: `Transpose -12 (Octave ↓)` and `Transpose +12 (Octave ↑)` call `phrase.transpose <nid> semitones=±12` **without** `replace_id=nid` (creating a clean derived branch).
- `Replace With…` dropdown (`_replaceable_named_nodes`):
  - Lists same-kind derived descendants of `node` first with a **`↳ `** prefix (e.g. `↳ 5/4 Xylo (Human…)`), followed by independent same-kind named siblings.
  - Clicking `Replace` (`btn_ctx_replace_apply`) automatically dispatches `node.splice` when `old_id` is an upstream ancestor of `new_id`, and `node.replace` otherwise.
- Derived child shortcut:
  - Right-clicking a derived node `B` whose primary same-kind parent `A` has `>= 1` external consumer or named tag shows a prominent 1-click action **`↳ Splice Into <Parent> Refs`** (`node.splice <A> <B>`).

## Worked Examples

- **POS-01 (1-hop Humanize splice):** `Xylo -> Render1` and `Xylo -> Xylo_Hum`. Running `node.splice Xylo Xylo_Hum` rewires `Render1`'s phrase input from `Xylo` to `Xylo_Hum` (`rewired_count == 1`), leaves `Xylo -> Xylo_Hum` intact, marks `Render1` `STALE`, and `undo` restores `Xylo -> Render1` in 1 step.
- **POS-02 (Multi-hop chain splice):** `Pad -> Arp -> Arp_Hum` and `Pad -> Render_Pad` + `Pad -> Track_Draft`. Running `node.splice Pad Arp_Hum` preserves `Pad -> Arp -> Arp_Hum` (`exclude_ids = {Arp, Arp_Hum}`) while rewiring `Render_Pad` and `Track_Draft` to `Arp_Hum` (`rewired_count == 2`) with zero cycles.
- **POS-03 (Clean Octave branch + UI Splice):** Right-clicking `Pad` → `Transpose -12 (Octave ↓)` creates `Pad (-12st)` WITHOUT altering `Pad -> Arp` or `Pad -> Render_Pad`. Right-clicking `Pad (-12st)` then shows `↳ Splice Into Pad Refs`, and clicking it splices `Pad (-12st)` cleanly into `Pad`'s external consumers.
- **NEG-01 (Fail-closed guards):** Calling `node.splice A B` where `B` is unrelated to `A` (not a descendant), or `kind(A) != kind(B)`, or `A == B` fails closed with `ok=False` and zero graph mutation.
