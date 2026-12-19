"""Pure-Python Provenance-First Extensible DAG (`core/graph.py`).

Enforces:
- Extensible node kinds (`text`, `decimal`, `song_map`, `phrase`, `voice`, `realization`, ...)
- Strictly immutable derived nodes with multi-output `Derivation(command, inputs, output_key, params)`
- Idempotent `derive()` / `derive_many()` via deterministic `recipe_hash`
- Explicit `thaw()` editable copies with removable `ThawOrigin`
- Transitive `is_stale()` propagation & cycle prevention (`CycleError`)
- Exact Undo/Redo history and atomic JSON persistence
"""
from __future__ import annotations

import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Sequence

from .errors import (
    CycleError,
    DuplicateNodeError,
    EmptyLyricsError,
    ImmutableNodeError,
    InvalidThawError,
    MissingNodeError,
    NodeInUseError,
)
from .hashing import normalize_json_value
from .kinds import NodeKindRegistry, default_kind_registry
from .models import (
    Derivation,
    Node,
    ThawOrigin,
    compute_content_hash,
    compute_invocation_hash,
    compute_recipe_hash,
    normalize_inputs,
)

SCHEMA_VERSION = "super-studio-dag-v1"


class ProvenanceGraph:
    """In-memory Provenance-First DAG with Undo/Redo and atomic JSON persistence."""

    def __init__(self, registry: NodeKindRegistry | None = None) -> None:
        self._registry: NodeKindRegistry = registry if registry is not None else default_kind_registry()
        self._nodes: dict[str, Node] = {}
        self._tags: dict[str, str] = {}
        self._counter: int = 0
        self._undo_stack: list[tuple[dict[str, Node], dict[str, str], int]] = []
        self._redo_stack: list[tuple[dict[str, Node], dict[str, str], int]] = []

    @property
    def registry(self) -> NodeKindRegistry:
        return self._registry

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def __len__(self) -> int:
        return len(self._nodes)

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._nodes

    def _next_id(self, prefix: str) -> str:
        while True:
            self._counter += 1
            cand = f"{prefix}_{self._counter:04d}"
            if cand not in self._nodes:
                return cand

    def _push_undo(self) -> None:
        self._undo_stack.append((dict(self._nodes), dict(self._tags), self._counter))
        self._redo_stack.clear()

    def get(self, node_id: str) -> Node:
        node = self._nodes.get(node_id)
        if node is None:
            raise MissingNodeError(f"Node `{node_id}` does not exist")
        return node

    def nodes(self, *, kind: str | None = None) -> tuple[Node, ...]:
        if kind is None:
            return tuple(self._nodes.values())
        return tuple(n for n in self._nodes.values() if n.kind == kind)

    # ------------------------------------------------------------------
    # Named DAG Tags (semantic pointers like `project.bpm`, `project.key`)
    # ------------------------------------------------------------------

    def bind_tag(self, tag_name: str, node_id: str) -> Node:
        """Bind a named semantic tag (e.g. `project.bpm`, `project.key`) to an existing DAG node."""
        tag = tag_name.strip()
        if not tag:
            raise ValueError("Tag name must not be empty")
        target = self.get(node_id)
        if self._tags.get(tag) == node_id:
            return target
        self._push_undo()
        self._tags[tag] = node_id
        return target

    def unbind_tag(self, tag_name: str) -> bool:
        """Remove a named tag binding (undoable). Returns True if the tag existed."""
        tag = tag_name.strip()
        if tag not in self._tags:
            return False
        self._push_undo()
        del self._tags[tag]
        return True

    def resolve_tag(self, tag_name: str) -> Node:
        """Return the `Node` bound to `tag_name`, raising `KeyError` if unbound."""
        tag = tag_name.strip()
        if tag not in self._tags:
            raise KeyError(f"Tag `{tag}` is not bound in this graph")
        return self.get(self._tags[tag])

    def get_tag_node(self, tag_name: str) -> Node | None:
        """Return the `Node` bound to `tag_name`, or `None` if unbound."""
        nid = self._tags.get(tag_name.strip())
        return self._nodes.get(nid) if nid is not None else None

    def list_tags(self) -> dict[str, str]:
        """Return a sorted `{tag_name: node_id}` copy of all tag bindings."""
        return {k: self._tags[k] for k in sorted(self._tags.keys())}

    def tags_for_node(self, node_id: str) -> tuple[str, ...]:
        """Return all sorted tag names currently pointing to `node_id`."""
        self.get(node_id)
        return tuple(sorted(tag for tag, nid in self._tags.items() if nid == node_id))

    def find_derived(
        self,
        command: str,
        inputs: Mapping[str, str | Sequence[str]],
        *,
        output_key: str = "out",
        params: Mapping[str, Any] | None = None,
    ) -> Node | None:
        """Look up an existing idempotent derived node matching `(command, inputs, output_key, params)`."""
        norm_inputs = normalize_inputs(inputs)
        resolved_hashes = self._resolve_input_hashes(norm_inputs)
        norm_params = normalize_json_value(dict(params or {}))
        rec_hash = compute_recipe_hash(command, resolved_hashes, output_key, norm_params)
        return self._find_idempotent_match(command, norm_inputs, output_key, rec_hash)

    # ------------------------------------------------------------------
    # Graph structure & cycle validation
    # ------------------------------------------------------------------

    def _direct_upstream_ids(self, node: Node) -> tuple[str, ...]:
        if isinstance(node.origin, Derivation):
            return node.origin.input_node_ids()
        return ()

    def upstream(self, node_id: str, *, recursive: bool = True) -> tuple[str, ...]:
        """Return upstream dependency IDs of `node_id` (excluding `node_id` itself)."""
        start = self.get(node_id)
        direct = self._direct_upstream_ids(start)
        if not recursive:
            return direct
        visited: set[str] = set()
        ordered: list[str] = []
        stack = list(reversed(direct))
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            ordered.append(cur)
            cur_node = self._nodes.get(cur)
            if cur_node is not None:
                for parent in reversed(self._direct_upstream_ids(cur_node)):
                    if parent not in visited:
                        stack.append(parent)
        return tuple(ordered)

    def downstream(self, node_id: str, *, recursive: bool = True) -> tuple[str, ...]:
        """Return downstream derived node IDs that depend on `node_id`."""
        self.get(node_id)
        # Build reverse adjacency
        children: dict[str, list[str]] = {}
        for n in self._nodes.values():
            for up in self._direct_upstream_ids(n):
                children.setdefault(up, []).append(n.id)
        direct = tuple(children.get(node_id, ()))
        if not recursive:
            return direct
        visited: set[str] = set()
        ordered: list[str] = []
        stack = list(reversed(direct))
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            ordered.append(cur)
            for nxt in reversed(children.get(cur, ())):
                if nxt not in visited:
                    stack.append(nxt)
        return tuple(ordered)

    def _assert_no_cycle(self, target_id: str, upstream_ids: Sequence[str]) -> None:
        """Raise `CycleError` if making `target_id` depend on `upstream_ids` creates a cycle."""
        if target_id in upstream_ids:
            raise CycleError(f"Self-loop detected: node `{target_id}` cannot depend on itself")
        visited: set[str] = set()
        stack = list(upstream_ids)
        while stack:
            cur = stack.pop()
            if cur == target_id:
                raise CycleError(f"Cycle detected: `{target_id}` is already an upstream ancestor of `{upstream_ids}`")
            if cur in visited:
                continue
            visited.add(cur)
            cur_node = self._nodes.get(cur)
            if cur_node is not None:
                stack.extend(self._direct_upstream_ids(cur_node))

    def validate_acyclic(self) -> None:
        """Verify the entire graph is acyclic (3-color DFS), raising `CycleError` if not."""
        color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

        def dfs(nid: str) -> None:
            color[nid] = 1
            node = self._nodes[nid]
            for up in self._direct_upstream_ids(node):
                if up not in self._nodes:
                    raise MissingNodeError(f"Node `{nid}` references missing upstream node `{up}`")
                state = color.get(up, 0)
                if state == 1:
                    raise CycleError(f"Cycle detected involving `{nid}` -> `{up}`")
                if state == 0:
                    dfs(up)
            color[nid] = 2

        for nid in self._nodes:
            if color.get(nid, 0) == 0:
                dfs(nid)

    # ------------------------------------------------------------------
    # Source (editable) nodes
    # ------------------------------------------------------------------

    def create_node(
        self,
        kind: str,
        payload: Any,
        *,
        node_id: str | None = None,
        label: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> Node:
        """Create a new editable source node (`origin=None`)."""
        norm_payload = self._registry.validate_and_normalize(kind, payload)
        nid = node_id.strip() if node_id is not None else self._next_id(kind)
        if not nid:
            raise ValueError("node_id must not be empty")
        if nid in self._nodes:
            raise DuplicateNodeError(f"Node `{nid}` already exists")
        node = Node(
            id=nid,
            kind=kind,
            payload=norm_payload,
            content_hash=compute_content_hash(kind, norm_payload),
            origin=None,
            label=label,
            metadata=deepcopy(dict(metadata or {})),
        )
        self._push_undo()
        self._nodes[nid] = node
        return node

    def update_node(
        self,
        node_id: str,
        payload: Any,
        *,
        label: str | None = None,
    ) -> Node:
        """Update an editable (source or thawed) node.

        Raises `ImmutableNodeError` if `node_id` is a derived node.
        Returns the existing node without pushing an undo step if canonical content is unchanged.
        """
        existing = self.get(node_id)
        if existing.is_immutable:
            raise ImmutableNodeError(
                f"Derived node `{node_id}` is immutable; call `thaw({node_id!r})` to create an editable copy."
            )
        norm_payload = self._registry.validate_and_normalize(existing.kind, payload)
        new_hash = compute_content_hash(existing.kind, norm_payload)
        new_label = existing.label if label is None else label
        if new_hash == existing.content_hash and new_label == existing.label:
            return existing

        updated = Node(
            id=existing.id,
            kind=existing.kind,
            payload=norm_payload,
            content_hash=new_hash,
            origin=existing.origin,
            label=new_label,
            metadata=deepcopy(existing.metadata),
        )
        self._push_undo()
        self._nodes[node_id] = updated
        return updated

    def set_metadata(self, node_id: str, metadata: Mapping[str, Any]) -> Node:
        """Update non-semantic UI metadata on any node without altering `content_hash` or staleness."""
        existing = self.get(node_id)
        new_meta = deepcopy(dict(metadata))
        if new_meta == existing.metadata:
            return existing
        updated = Node(
            id=existing.id,
            kind=existing.kind,
            payload=deepcopy(existing.payload),
            content_hash=existing.content_hash,
            origin=existing.origin,
            label=existing.label,
            metadata=new_meta,
        )
        self._push_undo()
        self._nodes[node_id] = updated
        return updated

    def delete_node(self, node_id: str, *, cascade: bool = False) -> tuple[str, ...]:
        """Delete `node_id` (and optionally all transitive downstream derived dependents) as one undoable step.

        Raises `NodeInUseError` if downstream derived nodes depend on `node_id` and `cascade=False`.
        Automatically unbinds any Named DAG Tags pointing to deleted nodes so tags stay valid.
        Returns the tuple of deleted node IDs.
        """
        self.get(node_id)
        deps = self.downstream(node_id, recursive=True)
        if deps and not cascade:
            raise NodeInUseError(
                f"Cannot delete node `{node_id}`: {len(deps)} downstream node(s) depend on it "
                f"({', '.join(deps[:5])}). Pass cascade=True to delete them together."
            )
        to_delete = (node_id, *deps)
        del_set = set(to_delete)
        self._push_undo()
        for nid in to_delete:
            self._nodes.pop(nid, None)
        for tag in [t for t, target in self._tags.items() if target in del_set]:
            del self._tags[tag]
        return to_delete

    def topological_order(self, node_ids: Sequence[str] | None = None) -> tuple[str, ...]:
        """Return `node_ids` (or all nodes) ordered upstream-before-downstream."""
        subset = set(self._nodes.keys()) if node_ids is None else {self.get(nid).id for nid in node_ids}
        visited: set[str] = set()
        order: list[str] = []

        def dfs(nid: str) -> None:
            if nid in visited:
                return
            visited.add(nid)
            node = self._nodes[nid]
            for up in self._direct_upstream_ids(node):
                if up in subset and up not in visited:
                    dfs(up)
            order.append(nid)

        for nid in list(self._nodes.keys()):
            if nid in subset and nid not in visited:
                dfs(nid)
        return tuple(order)

    # ------------------------------------------------------------------
    # Derived (immutable, idempotent, multi-output) nodes
    # ------------------------------------------------------------------

    def _resolve_input_hashes(self, norm_inputs: Mapping[str, tuple[str, ...]]) -> dict[str, list[str]]:
        resolved: dict[str, list[str]] = {}
        for slot, ids in norm_inputs.items():
            hashes: list[str] = []
            for nid in ids:
                if nid not in self._nodes:
                    raise MissingNodeError(f"Input slot `{slot}` references missing node `{nid}`")
                hashes.append(self._nodes[nid].content_hash)
            resolved[slot] = hashes
        return resolved

    def _validate_vocal_lyrics_contract(self, output_kind: str, norm_inputs: Mapping[str, tuple[str, ...]]) -> None:
        """INV-6: Vocal realizations MUST have canonical non-empty lyrics from an upstream Phrase or Text node."""
        if output_kind != "realization":
            return
        upstream_nodes: list[tuple[str, Node]] = []
        for slot, ids in norm_inputs.items():
            for nid in ids:
                upstream_nodes.append((slot, self._nodes[nid]))

        has_vocal_voice = any(
            node.kind == "voice" and node.payload.get("role") == "vocal" for _, node in upstream_nodes
        )
        if not has_vocal_voice:
            return

        for slot, node in upstream_nodes:
            if node.kind == "phrase":
                if str(node.payload.get("lyrics_text", "")).strip():
                    return
                if any(str(n.get("syllable", "")).strip() for n in node.payload.get("notes", [])):
                    return
            elif node.kind == "text":
                slot_l = slot.lower()
                role_l = str(node.payload.get("role", "")).lower()
                if ("lyric" in slot_l or role_l == "lyrics") and str(node.payload.get("value", "")).strip():
                    return

        raise EmptyLyricsError(
            "Vocal realization requires non-empty lyrics on an upstream `phrase` (lyrics_text or note syllables) "
            "or a `text` node wired into a lyrics slot."
        )

    def _find_idempotent_match(
        self,
        command: str,
        norm_inputs: dict[str, tuple[str, ...]],
        output_key: str,
        recipe_hash: str,
    ) -> Node | None:
        for node in self._nodes.values():
            orig = node.origin
            if (
                isinstance(orig, Derivation)
                and orig.recipe_hash == recipe_hash
                and orig.command == command
                and orig.inputs == norm_inputs
                and orig.output_key == output_key
            ):
                return node
        return None

    def derive(
        self,
        command: str,
        inputs: Mapping[str, str | Sequence[str]],
        kind: str,
        payload: Any,
        *,
        output_key: str = "out",
        params: Mapping[str, Any] | None = None,
        node_id: str | None = None,
        label: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> Node:
        """Create (or idempotently reuse) a single immutable derived node."""
        if not command.strip():
            raise ValueError("Derivation command must not be empty")
        if not output_key.strip():
            raise ValueError("Derivation output_key must not be empty")

        norm_inputs = normalize_inputs(inputs)
        all_upstream = [nid for ids in norm_inputs.values() for nid in ids]
        if node_id is not None:
            self._assert_no_cycle(node_id.strip(), all_upstream)

        resolved_hashes = self._resolve_input_hashes(norm_inputs)
        norm_params = normalize_json_value(dict(params or {}))
        norm_payload = self._registry.validate_and_normalize(kind, payload)
        self._validate_vocal_lyrics_contract(kind, norm_inputs)

        inv_hash = compute_invocation_hash(command, resolved_hashes, norm_params)
        rec_hash = compute_recipe_hash(command, resolved_hashes, output_key, norm_params)

        existing = self._find_idempotent_match(command, norm_inputs, output_key, rec_hash)
        if existing is not None and (node_id is None or node_id.strip() == existing.id):
            return existing

        nid = node_id.strip() if node_id is not None else self._next_id(kind)
        if not nid:
            raise ValueError("node_id must not be empty")
        if nid in self._nodes:
            raise DuplicateNodeError(f"Node `{nid}` already exists")

        node = Node(
            id=nid,
            kind=kind,
            payload=norm_payload,
            content_hash=compute_content_hash(kind, norm_payload),
            origin=Derivation(
                command=command,
                inputs=norm_inputs,
                output_key=output_key,
                params=norm_params,
                recipe_hash=rec_hash,
                invocation_hash=inv_hash,
            ),
            label=label,
            metadata=deepcopy(dict(metadata or {})),
        )
        self._push_undo()
        self._nodes[nid] = node
        return node

    def derive_many(
        self,
        command: str,
        inputs: Mapping[str, str | Sequence[str]],
        outputs: Mapping[str, tuple[str, Any]],
        *,
        params: Mapping[str, Any] | None = None,
        node_ids: Mapping[str, str] | None = None,
        labels: Mapping[str, str] | None = None,
    ) -> dict[str, Node]:
        """Atomically create (or idempotently reuse) multiple sibling derived nodes from one command.

        Each entry in `outputs` maps `output_key -> (kind, payload)`.
        All siblings share the same `invocation_hash` and are distinguished by `output_key`.
        """
        if not command.strip():
            raise ValueError("Derivation command must not be empty")
        if not outputs:
            raise ValueError("derive_many requires at least one output")

        norm_inputs = normalize_inputs(inputs)
        all_upstream = [nid for ids in norm_inputs.values() for nid in ids]
        explicit_ids = dict(node_ids or {})
        for out_key, explicit_id in explicit_ids.items():
            self._assert_no_cycle(explicit_id.strip(), all_upstream)

        resolved_hashes = self._resolve_input_hashes(norm_inputs)
        norm_params = normalize_json_value(dict(params or {}))
        inv_hash = compute_invocation_hash(command, resolved_hashes, norm_params)

        # Phase 1: Validate every output before mutating anything
        planned: list[tuple[str, str, dict[str, Any], str, Node | None]] = []
        for out_key in sorted(outputs.keys()):
            if not out_key.strip():
                raise ValueError("output_key must not be empty")
            kind, raw_payload = outputs[out_key]
            norm_payload = self._registry.validate_and_normalize(kind, raw_payload)
            self._validate_vocal_lyrics_contract(kind, norm_inputs)
            rec_hash = compute_recipe_hash(command, resolved_hashes, out_key, norm_params)
            match = self._find_idempotent_match(command, norm_inputs, out_key, rec_hash)
            if match is not None and (out_key not in explicit_ids or explicit_ids[out_key].strip() == match.id):
                planned.append((out_key, kind, norm_payload, rec_hash, match))
            else:
                planned.append((out_key, kind, norm_payload, rec_hash, None))

        # Full idempotent cache hit: zero mutation, zero undo stack churn
        if all(match is not None for _, _, _, _, match in planned):
            return {out_key: match for out_key, _, _, _, match in planned if match is not None}

        # Check explicit ID uniqueness before pushing undo
        used_new_ids: set[str] = set()
        for out_key, _, _, _, match in planned:
            if match is not None:
                continue
            if out_key in explicit_ids:
                nid = explicit_ids[out_key].strip()
                if not nid:
                    raise ValueError(f"Empty node_id for output_key `{out_key}`")
                if nid in self._nodes or nid in used_new_ids:
                    raise DuplicateNodeError(f"Node `{nid}` already exists")
                used_new_ids.add(nid)

        # Phase 2: Commit atomically as a single undoable step
        self._push_undo()
        result: dict[str, Node] = {}
        lbls = dict(labels or {})
        for out_key, kind, norm_payload, rec_hash, match in planned:
            if match is not None:
                result[out_key] = match
                continue
            nid = explicit_ids[out_key].strip() if out_key in explicit_ids else self._next_id(kind)
            node = Node(
                id=nid,
                kind=kind,
                payload=norm_payload,
                content_hash=compute_content_hash(kind, norm_payload),
                origin=Derivation(
                    command=command,
                    inputs=norm_inputs,
                    output_key=out_key,
                    params=norm_params,
                    recipe_hash=rec_hash,
                    invocation_hash=inv_hash,
                ),
                label=lbls.get(out_key, ""),
                metadata={},
            )
            self._nodes[nid] = node
            result[out_key] = node
        return result

    def sibling_outputs(self, node_id: str) -> tuple[Node, ...]:
        """Return all derived nodes produced by the same multi-output command invocation."""
        node = self.get(node_id)
        if not isinstance(node.origin, Derivation):
            return ()
        inv = node.origin.invocation_hash
        return tuple(
            n for n in self._nodes.values() if isinstance(n.origin, Derivation) and n.origin.invocation_hash == inv
        )

    def fork_derivation(
        self,
        derived_node_id: str,
        payload: Any,
        *,
        input_overrides: Mapping[str, str | Sequence[str]] | None = None,
        param_overrides: Mapping[str, Any] | None = None,
        command_override: str | None = None,
        output_key_override: str | None = None,
        node_id: str | None = None,
        label: str | None = None,
    ) -> Node:
        """Create a sibling derived node by cloning an existing derivation recipe with overrides.

        Preserves the original derived node intact for 1-click model upgrades and A/B comparison.
        """
        src = self.get(derived_node_id)
        if not isinstance(src.origin, Derivation):
            raise ValueError(f"Node `{derived_node_id}` is not a derived node and cannot be forked as a derivation")
        merged_inputs: dict[str, str | Sequence[str]] = {k: v for k, v in src.origin.inputs.items()}
        if input_overrides:
            merged_inputs.update(input_overrides)
        merged_params = deepcopy(src.origin.params)
        if param_overrides:
            merged_params.update(param_overrides)
        return self.derive(
            command=command_override or src.origin.command,
            inputs=merged_inputs,
            kind=src.kind,
            payload=payload,
            output_key=output_key_override or src.origin.output_key,
            params=merged_params,
            node_id=node_id,
            label=src.label if label is None else label,
        )

    def recompute_stale(self, node_id: str, new_payload: Any) -> Node:
        """Re-materialize a stale derived node in place with updated upstream hashes.

        Idempotent no-op if the node is not stale. Raises `ValueError` if not a derived node.
        """
        existing = self.get(node_id)
        if not isinstance(existing.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node")
        if not self.is_stale(node_id):
            return existing
        norm_payload = self._registry.validate_and_normalize(existing.kind, new_payload)
        self._validate_vocal_lyrics_contract(existing.kind, existing.origin.inputs)
        resolved_hashes = self._resolve_input_hashes(existing.origin.inputs)
        new_inv = compute_invocation_hash(existing.origin.command, resolved_hashes, existing.origin.params)
        new_rec = compute_recipe_hash(
            existing.origin.command, resolved_hashes, existing.origin.output_key, existing.origin.params
        )
        refreshed = Node(
            id=existing.id,
            kind=existing.kind,
            payload=norm_payload,
            content_hash=compute_content_hash(existing.kind, norm_payload),
            origin=Derivation(
                command=existing.origin.command,
                inputs=existing.origin.inputs,
                output_key=existing.origin.output_key,
                params=deepcopy(existing.origin.params),
                recipe_hash=new_rec,
                invocation_hash=new_inv,
            ),
            label=existing.label,
            metadata=deepcopy(existing.metadata),
        )
        self._push_undo()
        self._nodes[node_id] = refreshed
        return refreshed

    # ------------------------------------------------------------------
    # Thaw (editable copy with detachable ThawOrigin)
    # ------------------------------------------------------------------

    def thaw(
        self,
        source_node_id: str,
        *,
        new_node_id: str | None = None,
        label: str | None = None,
    ) -> Node:
        """Create an editable copy of an immutable derived (or any) node with a detachable `ThawOrigin`."""
        src = self.get(source_node_id)
        nid = new_node_id.strip() if new_node_id is not None else self._next_id(f"{src.kind}_edit")
        if not nid:
            raise ValueError("new_node_id must not be empty")
        if nid in self._nodes:
            raise DuplicateNodeError(f"Node `{nid}` already exists")
        thaw_origin = ThawOrigin(
            source_node_id=src.id,
            source_content_hash=src.content_hash,
            source_recipe_hash=src.origin.recipe_hash if isinstance(src.origin, Derivation) else None,
        )
        copy_node = Node(
            id=nid,
            kind=src.kind,
            payload=deepcopy(src.payload),
            content_hash=src.content_hash,
            origin=thaw_origin,
            label=(f"{src.label} (editable)" if src.label else "") if label is None else label,
            metadata=deepcopy(src.metadata),
        )
        self._push_undo()
        self._nodes[nid] = copy_node
        return copy_node

    def detach_thaw_origin(self, node_id: str) -> Node:
        """Remove the `ThawOrigin` lineage link from a thawed node, making it a standalone source node."""
        node = self.get(node_id)
        if not isinstance(node.origin, ThawOrigin):
            raise InvalidThawError(
                f"Node `{node_id}` does not have a ThawOrigin to detach (origin={type(node.origin).__name__})"
            )
        detached = Node(
            id=node.id,
            kind=node.kind,
            payload=deepcopy(node.payload),
            content_hash=node.content_hash,
            origin=None,
            label=node.label,
            metadata=deepcopy(node.metadata),
        )
        self._push_undo()
        self._nodes[node_id] = detached
        return detached

    def is_thaw_source_changed(self, node_id: str) -> bool:
        """Informational check: has the source node a thawed copy came from changed or become stale?"""
        node = self.get(node_id)
        if not isinstance(node.origin, ThawOrigin):
            return False
        src = self._nodes.get(node.origin.source_node_id)
        if src is None:
            return True
        if src.content_hash != node.origin.source_content_hash:
            return True
        return self.is_stale(src.id)

    # ------------------------------------------------------------------
    # Staleness (direct + transitive)
    # ------------------------------------------------------------------

    def compute_current_recipe_hash(self, node_id: str) -> str:
        """Recompute the expected `recipe_hash` for a derived node from current upstream content hashes."""
        node = self.get(node_id)
        if not isinstance(node.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node")
        resolved_hashes = self._resolve_input_hashes(node.origin.inputs)
        return compute_recipe_hash(
            node.origin.command, resolved_hashes, node.origin.output_key, node.origin.params
        )

    def is_stale(self, node_id: str) -> bool:
        """Return True iff `node_id` is derived and its direct or transitive upstream inputs changed."""
        memo: dict[str, bool] = {}

        def _check(nid: str) -> bool:
            if nid in memo:
                return memo[nid]
            node = self.get(nid)
            if not isinstance(node.origin, Derivation):
                memo[nid] = False
                return False
            for up_id in node.origin.input_node_ids():
                if up_id not in self._nodes:
                    memo[nid] = True
                    return True
                if _check(up_id):
                    memo[nid] = True
                    return True
            expected = self.compute_current_recipe_hash(nid)
            stale = expected != node.origin.recipe_hash
            memo[nid] = stale
            return stale

        return _check(node_id)

    def stale_nodes(self) -> tuple[str, ...]:
        """Return IDs of all currently stale derived nodes."""
        return tuple(nid for nid in self._nodes if self.is_stale(nid))

    # ------------------------------------------------------------------
    # Undo / Redo
    # ------------------------------------------------------------------

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append((dict(self._nodes), dict(self._tags), self._counter))
        self._nodes, self._tags, self._counter = self._undo_stack.pop()
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append((dict(self._nodes), dict(self._tags), self._counter))
        self._nodes, self._tags, self._counter = self._redo_stack.pop()
        return True

    # ------------------------------------------------------------------
    # Serialization & Atomic Persistence
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "counter": self._counter,
            "tags": self.list_tags(),
            "nodes": [node.to_dict() for node in self._nodes.values()],
        }

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        registry: NodeKindRegistry | None = None,
    ) -> "ProvenanceGraph":
        graph = cls(registry=registry)
        graph._counter = int(data.get("counter", 0))
        raw_nodes = data.get("nodes") or []
        for raw in raw_nodes:
            node = Node.from_dict(raw)
            norm_payload = graph._registry.validate_and_normalize(node.kind, node.payload)
            expected_hash = compute_content_hash(node.kind, norm_payload)
            if node.id in graph._nodes:
                raise DuplicateNodeError(f"Duplicate node ID in serialized graph: `{node.id}`")
            graph._nodes[node.id] = Node(
                id=node.id,
                kind=node.kind,
                payload=norm_payload,
                content_hash=expected_hash,
                origin=node.origin,
                label=node.label,
                metadata=deepcopy(node.metadata),
            )
        graph.validate_acyclic()
        raw_tags = data.get("tags") or {}
        if not isinstance(raw_tags, Mapping):
            raise ValueError("Serialized `tags` must be a mapping")
        for tag_name, target_id in raw_tags.items():
            tag = str(tag_name).strip()
            nid = str(target_id)
            if not tag:
                raise ValueError("Serialized tag name must not be empty")
            if nid not in graph._nodes:
                raise MissingNodeError(f"Serialized tag `{tag}` references missing node `{nid}`")
            graph._tags[tag] = nid
        return graph

    def save_json(self, path: Path | str) -> Path:
        """Atomically persist the graph to UTF-8 JSON (`tempfile` + `fsync` + `os.replace`)."""
        dst = Path(path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=f".{dst.name}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, dst)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        return dst

    @classmethod
    def load_json(
        cls,
        path: Path | str,
        *,
        registry: NodeKindRegistry | None = None,
    ) -> "ProvenanceGraph":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw, registry=registry)
