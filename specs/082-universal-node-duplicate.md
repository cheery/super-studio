# SPEC-082: Universal Node Duplication (`node.duplicate` & DAG Right-Click `✦ Duplicate as New`) (`WRK-084`)

> Status: **Accepted** · Card: `WRK-084` · Owner: Core Graph + CommandBus + Gesso Context Menu

## 1. Problem & Motivation

Previously, only derived nodes offered `"Thaw Editable Copy"` in the right-click `NodeContextMenu`, and there was no universal way to duplicate an editable `phrase`, `voice`, `track`, `mix_board`, `mix_channel`, `fx_chain`, `curve`, `score`, `decimal`, `text`, or `realization` directly from the DAG Canvas or Left DAG Outliner right-click menu.

## 2. Contract

### 2.1 `ProvenanceGraph.duplicate_node(source_node_id, *, name=None, label=None) -> Node` (`core/graph.py`)
- Pure stdlib (`G06` clean) and **atomic 1-step Undo** (`_push_undo()` once before creating the clone and any private sub-nodes).
- Collision-free naming: strips any trailing ` (Copy)` or ` (Copy N)` suffix from the source display name and picks the first unused `<Base> (Copy)`, `<Base> (Copy 2)`, `<Base> (Copy 3)`… across existing nodes of the same `kind`.
- Kind-aware private sub-node isolation so editing the duplicate NEVER mutates the original:
  - `phrase`: deep-copies `payload` & `metadata`, updates `payload["name"]`, and clones any `automations[*].curve_node_id` `curve` nodes.
  - `track`: deep-copies `payload` & `metadata`, updates `payload["name"]`, and clones any `automations[*].curve_node_id` `curve` nodes.
  - `mix_channel`: deep-copies `payload` & `metadata`, updates `payload["name"]`, and clones private `gain_node_id`, `pan_node_id`, `fx_chain_node_id`, and `sends[*].level_node_id` nodes.
  - `mix_board`: deep-copies `payload` & `metadata`, updates `payload["name"]`, clones private `gain_node_id`, `target_lufs_node_id`, and `fx_chain_node_id` while sharing `channel_ids` (creating an instant independent Mix Variant).
  - Derived `phrase.arrange` board: preserves `Derivation("phrase.arrange", ...)` with deep-copied `inputs` & `params` so duplicated Motif Boards remain editable in `ƒ Lab`.
  - All other kinds (`voice`, `fx_chain`, `curve`, `score`, `text`, `decimal`, `realization`, derived `phrase`, etc.): creates a standalone editable `Source` node (`origin=None`) with deep-copied `payload` & `metadata`.

### 2.2 CommandBus & Universal Context Menu
- `node.duplicate <node_id> [name="..."] [open=false]` in `ui/cmd/procedural_lab.py`:
  - Fail-closed if `<node_id>` is missing or unknown.
  - Persists to `studio.json`, selects the newly created node (`on_node_selected` or `view_focus(..., open_editor=True)` when `open=true`), and collapses into 1 Undo step.
- Universal right-click `NodeContextMenu` (`ui/gesso_app.py::_build_context_menu_items`):
  - Exposes **`✦ Duplicate as New`** near the top of EVERY node's right-click menu across DAG Canvas, Left DAG Outliner, Breadcrumb chips, `ƒ Lab`, and Node Inspector `⋮ Node Menu`.

## 3. Worked Examples (`POS` / `NEG`)

- **POS-01 (Phrase + Private Curve Isolation):** Duplicating `phrase_piano` with an attached `vocal.effort` curve creates `"Evening Piano Motif (Copy)"` with a fresh `curve` node ID; editing notes or the curve on the copy leaves the original untouched, and a single `undo` removes both the copied phrase and its cloned curve.
- **POS-02 (Mix Channel Isolation):** Duplicating `ch_piano` creates `"Mix: Piano (Copy)"` with independent `gain_node_id`, `pan_node_id`, `fx_chain_node_id`, and send `level_node_id`.
- **POS-03 (Collision-Free Numbering):** Duplicating twice yields `"Motif 1 (Copy)"` then `"Motif 1 (Copy 2)"` (and duplicating `"Motif 1 (Copy)"` yields `"Motif 1 (Copy 2)"`, never `"(Copy) (Copy)"`).
- **NEG-01 (Unknown Node):** `node.duplicate nonexistent_id` fails closed with an error without mutating the graph.
