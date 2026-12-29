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
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .errors import (
    CycleError,
    DuplicateNodeError,
    EmptyLyricsError,
    ImmutableNodeError,
    InvalidThawError,
    MissingNodeError,
    NodeInUseError,
    PayloadValidationError,
    SchemaVersionError,
)
from .hashing import normalize_json_value, sha256_hex
from .kinds import NodeKindRegistry, default_kind_registry, extract_structural_refs, rewrite_structural_refs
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

MigrationStep = tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]

# Registered pure schema migrations (`from_version -> (to_version, transform_fn)`).
# Keep every step pure stdlib and deterministic (`G06-core-boundary` clean, `SPEC-042`).
SCHEMA_MIGRATIONS: dict[str, MigrationStep] = {}


def migrate_graph_dict(
    data: Mapping[str, Any],
    *,
    migrations: Mapping[str, MigrationStep] | None = None,
    target_version: str = SCHEMA_VERSION,
) -> tuple[dict[str, Any], list[str]]:
    """Upgrade a serialized `ProvenanceGraph` dictionary to `target_version`.

    - Missing/empty `schema_version` (earliest pre-tag files) is normalized to `super-studio-dag-v1`.
    - Walks registered `from_ver -> (to_ver, fn)` steps with a cycle guard.
    - Raises `SchemaVersionError` if an unknown/future version has no migration path.
    """
    if not isinstance(data, Mapping):
        raise SchemaVersionError("Serialized project root must be a JSON object")
    cur: dict[str, Any] = deepcopy(dict(data))
    applied: list[str] = []
    raw_ver = cur.get("schema_version")
    if raw_ver is None or (isinstance(raw_ver, str) and not raw_ver.strip()):
        cur_ver = "super-studio-dag-v1"
        cur["schema_version"] = cur_ver
        applied.append(f"legacy->{cur_ver}")
    elif isinstance(raw_ver, str):
        cur_ver = raw_ver.strip()
    else:
        raise SchemaVersionError(f"Invalid `schema_version` type: {type(raw_ver).__name__}")

    reg: Mapping[str, MigrationStep] = SCHEMA_MIGRATIONS if migrations is None else migrations
    visited: set[str] = {cur_ver}
    hops = 0
    while cur_ver != target_version:
        step = reg.get(cur_ver)
        if step is None:
            raise SchemaVersionError(
                f"Unsupported project schema_version `{cur_ver}` (current: `{target_version}`)"
            )
        next_ver, fn = step
        hops += 1
        if hops > 32 or next_ver in visited:
            raise SchemaVersionError(
                f"Migration cycle detected while upgrading `{cur_ver}` -> `{next_ver}`"
            )
        cur = deepcopy(dict(fn(cur)))
        cur["schema_version"] = next_ver
        applied.append(f"{cur_ver}->{next_ver}")
        visited.add(next_ver)
        cur_ver = next_ver

    return cur, applied


@dataclass(frozen=True)
class ExternalSyncDiff:
    """Summary of graph changes applied from an external `studio.json` reload (`SPEC-030`)."""

    added: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    tags_changed: tuple[str, ...] = ()

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.updated or self.removed or self.tags_changed)

    def summary(self, graph: "ProvenanceGraph | None" = None) -> str:
        if not self.has_changes:
            return ""
        total_node_changes = len(self.added) + len(self.updated) + len(self.removed)
        if total_node_changes == 1 and not self.tags_changed:
            if self.added:
                nid = self.added[0]
                disp = graph._node_display_name(graph.get(nid)) if (graph is not None and nid in graph) else nid
                return f"+{disp}"
            if self.updated:
                nid = self.updated[0]
                disp = graph._node_display_name(graph.get(nid)) if (graph is not None and nid in graph) else nid
                return f"~{disp}"
            return f"-{self.removed[0]}"
        parts: list[str] = []
        if self.added:
            parts.append(f"+{len(self.added)}")
        if self.updated:
            parts.append(f"~{len(self.updated)}")
        if self.removed:
            parts.append(f"-{len(self.removed)}")
        if self.tags_changed:
            parts.append(f"{len(self.tags_changed)} tag" + ("s" if len(self.tags_changed) != 1 else ""))
        return ", ".join(parts)


class ProvenanceGraph:
    """In-memory Provenance-First DAG with Undo/Redo and atomic JSON persistence."""

    def __init__(self, registry: NodeKindRegistry | None = None) -> None:
        self._registry: NodeKindRegistry = registry if registry is not None else default_kind_registry()
        self._nodes: dict[str, Node] = {}
        self._migration_history: tuple[str, ...] = ()
        self._tags: dict[str, str] = {}
        self._counter: int = 0
        self._version: int = 0
        self._cache_version: int = -1
        self._owners_index: dict[str, tuple[str, ...]] = {}
        self._children_index: dict[str, tuple[str, ...]] = {}
        self._stale_cache: dict[str, bool] = {}
        self._undo_stack: list[tuple[dict[str, Node], dict[str, str], int]] = []
        self._redo_stack: list[tuple[dict[str, Node], dict[str, str], int]] = []

    @property
    def version(self) -> int:
        """Monotonic mutation revision counter (invalidates read-only UI/graph caches in O(1))."""
        return self._version

    def _invalidate_caches(self) -> None:
        self._version += 1
        self._cache_version = -1

    def _ensure_read_cache(self) -> None:
        if self._cache_version == self._version:
            return
        owners_tmp: dict[str, list[str]] = {}
        children_tmp: dict[str, list[str]] = {}
        for n in self._nodes.values():
            nid = n.id
            for dep in self._direct_dependency_ids(n):
                if dep != nid:
                    owners_tmp.setdefault(dep, []).append(nid)
            for up in self._direct_upstream_ids(n):
                children_tmp.setdefault(up, []).append(nid)
        self._owners_index = {k: tuple(v) for k, v in owners_tmp.items()}
        self._children_index = {k: tuple(v) for k, v in children_tmp.items()}
        self._stale_cache = {}
        self._cache_version = self._version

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
        self._invalidate_caches()

    def get(self, node_id: str) -> Node:
        node = self._nodes.get(node_id)
        if node is None:
            raise MissingNodeError(f"Node `{node_id}` does not exist")
        return node

    def nodes(self, *, kind: str | None = None) -> tuple[Node, ...]:
        if kind is None:
            return tuple(self._nodes.values())
        return tuple(n for n in self._nodes.values() if n.kind == kind)

    def named_nodes(self, *, kind: str | None = None) -> tuple[Node, ...]:
        """Return only user-named (documented, visible & shareable) nodes."""
        return tuple(n for n in self.nodes(kind=kind) if n.is_named)

    def unnamed_nodes(self, *, kind: str | None = None) -> tuple[Node, ...]:
        """Return unnamed (private/local) nodes hidden from shared pickers by default."""
        return tuple(n for n in self.nodes(kind=kind) if not n.is_named)

    def owner_ids(self, node_id: str) -> tuple[str, ...]:
        """Return all node IDs referencing `node_id` via Derivation inputs or structural refs."""
        self.get(node_id)
        self._ensure_read_cache()
        return self._owners_index.get(node_id, ())

    @staticmethod
    def _node_display_name(node: Node) -> str:
        if node.name:
            return node.name
        if node.label:
            return node.label
        if isinstance(node.payload, dict) and node.payload.get("name"):
            return str(node.payload["name"])
        return node.id

    def _compute_derived_auto_label(self, node: Node, *, old_root_disp: str = "", new_root_disp: str = "") -> str | None:
        """Compute canonical auto-generated display label for a derived node (`SPEC-027`)."""
        if not isinstance(node.origin, Derivation):
            return None
        orig = node.origin
        cmd = orig.command
        inp = orig.inputs
        params = orig.params

        def _first_disp(key: str) -> str | None:
            ids = inp.get(key)
            if not ids:
                return None
            nid = ids[0]
            if nid not in self._nodes:
                return None
            return self._node_display_name(self._nodes[nid])

        if cmd.startswith("audio.render.") or cmd.startswith("render."):
            v_disp = _first_disp("voice")
            p_disp = _first_disp("phrase")
            if v_disp and p_disp:
                return f"{v_disp} ({p_disp})"
        elif cmd == "phrase.transpose":
            s_disp = _first_disp("phrase")
            if s_disp:
                semi = int(params.get("semitones", 0))
                sign = "+" if semi >= 0 else ""
                return f"{s_disp} ({sign}{semi}st)"
        elif cmd == "decimal.transform":
            s_disp = _first_disp("value")
            if s_disp:
                op = str(params.get("op", "scale")).lower()
                if op == "scale" and "factor" in params:
                    return f"{s_disp} (×{params['factor']})"
                if op == "offset" and "delta" in params:
                    d_s = str(params["delta"])
                    sign = "" if d_s.startswith("-") else "+"
                    return f"{s_disp} ({sign}{d_s})"
        elif cmd == "arrangement.render":
            t_disp = _first_disp("track")
            m_disp = _first_disp("mixer") or "Dry"
            if t_disp:
                return f"{t_disp} × {m_disp}"
        elif cmd == "score.to_track":
            s_disp = _first_disp("score")
            if s_disp:
                return f"{s_disp} (Track)"
        elif cmd == "track.bounce":
            t_disp = _first_disp("track")
            if t_disp:
                return f"Bounce: {t_disp}"
        elif cmd == "fx.apply":
            s_disp = _first_disp("source")
            if s_disp:
                return f"FX: {s_disp}"
        elif cmd == "mix.bounce":
            b_disp = _first_disp("board")
            if b_disp:
                return f"Mix: {b_disp}"
        elif cmd == "phrase.repeat":
            s_disp = _first_disp("phrase")
            if s_disp:
                times = int(params.get("times", 2))
                return f"{s_disp} (×{times})"
        elif cmd == "phrase.arpeggiate":
            s_disp = _first_disp("phrase")
            if s_disp:
                pat = str(params.get("pattern", "up")).strip().lower()
                return f"{s_disp} (Arp {pat})"
        elif cmd == "phrase.harmonize":
            s_disp = _first_disp("phrase")
            if s_disp:
                deg = int(params.get("degree", 3))
                sign = "+" if deg > 0 else ""
                return f"{s_disp} (Harm {sign}{deg})"
        elif cmd == "phrase.split_voice":
            s_disp = _first_disp("phrase")
            if s_disp:
                role = str(params.get("voice_role") or "").strip()
                if not role:
                    role = f"Voice {int(params.get('voice_index', 0)) + 1}"
                return f"{s_disp} ({role})"
        elif cmd == "phrase.humanize":
            s_disp = _first_disp("phrase")
            if s_disp:
                return f"{s_disp} (Humanized)"
        elif cmd == "phrase.slice":
            s_disp = _first_disp("phrase")
            if s_disp:
                sb = float(params.get("start_bar", 0.0))
                eb = params.get("end_bar")
                eb_s = f"{float(eb):g}" if eb is not None else "end"
                return f"{s_disp} (Slice {sb:g}-{eb_s})"
        elif cmd == "phrase.invert":
            s_disp = _first_disp("phrase")
            if s_disp:
                dia = bool(params.get("diatonic", True))
                return f"{s_disp} (Invert{' dia' if dia else ' chr'})"
        elif cmd == "phrase.retrograde":
            s_disp = _first_disp("phrase")
            if s_disp:
                return f"{s_disp} (Retro)"
        elif cmd == "phrase.scale_time":
            s_disp = _first_disp("phrase")
            if s_disp:
                fac = float(params.get("factor", 0.5))
                return f"{s_disp} (×{fac:g}t)"
        elif cmd == "phrase.arrange":
            return None
        elif cmd == "phrase.apply_rhythm":
            h_disp = _first_disp("harmony")
            if h_disp:
                mode = str(params.get("mode", "chord")).strip().lower()
                return f"{h_disp} × {mode}"
        elif cmd == "phrase.concat":
            pids = list(orig.inputs.get("phrases") or ())
            if len(pids) >= 2:
                names = [
                    (self._node_display_name(self._nodes[pid]) if pid in self._nodes else "Phrase") or "Phrase"
                    for pid in pids
                ]
                a, b = names[0], names[1]
                b_short = b[len(a) + 1 :].strip() if (b.startswith(a + " ") and len(b) > len(a) + 1) else b
                out = f"{a} + {b_short}" if len(names) == 2 else f"{a} + {b_short} (+{len(names) - 2})"
                return out if len(out) <= 48 else (out[:47].rstrip() + "…")
        if old_root_disp and new_root_disp:
            cur = node.label or node.name
            if cur.startswith(old_root_disp + " "):
                return new_root_disp + cur[len(old_root_disp) :]
            if cur.startswith(old_root_disp + " ("):
                return new_root_disp + cur[len(old_root_disp) :]
        return None

    def rename_node(self, node_id: str, new_name: str) -> Node:
        """Set or clear a node's documentation `name` (never changing `id` or `content_hash`).

        Automatically propagates updated auto-generated labels to unnamed/auto-named downstream
        derived nodes in topological order while preserving explicit custom user names (`SPEC-027`).
        Clearing `name` to `""` makes a node private/unnamed, which is rejected with
        `NodeInUseError` if multiple owners currently share it.
        """
        existing = self.get(node_id)
        cleaned = new_name.strip()
        if cleaned == existing.name:
            return existing
        if not cleaned and len(self.owner_ids(node_id)) > 1:
            raise NodeInUseError(
                f"Cannot clear name on shared node `{node_id}` (`{existing.name}`): "
                f"referenced by {len(self.owner_ids(node_id))} owners."
            )

        old_disp = self._node_display_name(existing)
        ds_ids = self.downstream(node_id)
        # Snapshot old auto-labels BEFORE applying the rename so we can detect auto-named vs custom-named nodes
        old_auto_by_id: dict[str, str] = {}
        for did in ds_ids:
            dn = self._nodes.get(did)
            if dn is not None and isinstance(dn.origin, Derivation):
                oa = self._compute_derived_auto_label(dn)
                if oa is not None:
                    old_auto_by_id[did] = oa

        new_label = cleaned if (cleaned and (not existing.label or existing.label == old_disp)) else existing.label
        renamed = Node(
            id=existing.id,
            kind=existing.kind,
            payload=deepcopy(existing.payload),
            content_hash=existing.content_hash,
            origin=existing.origin,
            name=cleaned,
            label=new_label,
            metadata=deepcopy(existing.metadata),
        )
        self._push_undo()
        self._nodes[node_id] = renamed

        # Propagate auto-generated labels downstream in topological order (zero content_hash/staleness churn!)
        new_disp = self._node_display_name(renamed)
        for did in ds_ids:
            dn = self._nodes.get(did)
            if dn is None or not isinstance(dn.origin, Derivation):
                continue
            new_auto = self._compute_derived_auto_label(dn, old_root_disp=old_disp, new_root_disp=new_disp)
            if not new_auto:
                continue
            old_auto = old_auto_by_id.get(did)
            # Preserve explicit custom user names; update unnamed derived nodes & auto-named derived nodes
            if not dn.name:
                if dn.label != new_auto:
                    self._nodes[did] = Node(
                        id=dn.id,
                        kind=dn.kind,
                        payload=deepcopy(dn.payload),
                        content_hash=dn.content_hash,
                        origin=dn.origin,
                        name="",
                        label=new_auto,
                        metadata=deepcopy(dn.metadata),
                    )
            elif old_auto and dn.name == old_auto:
                if dn.name != new_auto or dn.label != new_auto:
                    self._nodes[did] = Node(
                        id=dn.id,
                        kind=dn.kind,
                        payload=deepcopy(dn.payload),
                        content_hash=dn.content_hash,
                        origin=dn.origin,
                        name=new_auto,
                        label=new_auto,
                        metadata=deepcopy(dn.metadata),
                    )
        return renamed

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

    def _direct_structural_refs(self, node: Node) -> tuple[str, ...]:
        """Return existing node IDs referenced structurally by an editable node's payload."""
        return tuple(ref for ref in extract_structural_refs(node.kind, node.payload) if ref in self._nodes)

    def _direct_dependency_ids(self, node: Node) -> tuple[str, ...]:
        """Union of Derivation inputs and structural references (used for cycles, hashing, and GC)."""
        seen: set[str] = set()
        out: list[str] = []
        for nid in (*self._direct_upstream_ids(node), *self._direct_structural_refs(node)):
            if nid not in seen:
                seen.add(nid)
                out.append(nid)
        return tuple(out)

    def effective_content_hash(self, node_id: str) -> str:
        """Hash of `node_id` including transitive content hashes of any structural references.

        For plain leaf nodes (`decimal`, `text`, `phrase`, `voice`, `fx_chain`), equals `node.content_hash`.
        For composite editable nodes (`mix_channel`, `mix_board`, `track`), incorporates referenced
        parameter/FX/submix hashes so editing a private `Decimal` or shared `fx_chain` automatically
        propagates `stale` to every downstream bounce!
        """
        memo: dict[str, str] = {}

        def _compute(nid: str, stack: set[str]) -> str:
            if nid in memo:
                return memo[nid]
            node = self.get(nid)
            refs = self._direct_structural_refs(node)
            if not refs:
                memo[nid] = node.content_hash
                return node.content_hash
            if nid in stack:
                raise CycleError(f"Cycle detected while computing effective hash for `{nid}`")
            stack.add(nid)
            ref_hashes = [(r, _compute(r, stack)) for r in refs]
            stack.remove(nid)
            h = sha256_hex({"content_hash": node.content_hash, "refs": ref_hashes})
            memo[nid] = h
            return h

        return _compute(node_id, set())

    def upstream(self, node_id: str, *, recursive: bool = True, include_structural: bool = False) -> tuple[str, ...]:
        """Return upstream dependency IDs of `node_id` (excluding `node_id` itself)."""
        start = self.get(node_id)
        edge_fn = self._direct_dependency_ids if include_structural else self._direct_upstream_ids
        direct = edge_fn(start)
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
                for parent in reversed(edge_fn(cur_node)):
                    if parent not in visited:
                        stack.append(parent)
        return tuple(ordered)

    def downstream(self, node_id: str, *, recursive: bool = True) -> tuple[str, ...]:
        """Return downstream derived node IDs that depend on `node_id`."""
        self.get(node_id)
        self._ensure_read_cache()
        direct = self._children_index.get(node_id, ())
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
            for nxt in reversed(self._children_index.get(cur, ())):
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
                stack.extend(self._direct_dependency_ids(cur_node))

    def validate_acyclic(self) -> None:
        """Verify the entire graph is acyclic across Derivations and structural refs (3-color DFS)."""
        self._validate_acyclic_map(self._nodes)

    @staticmethod
    def _validate_acyclic_map(nodes_map: Mapping[str, Node]) -> None:
        """3-color DFS cycle check over an arbitrary node map (used for atomic pre-commit validation)."""
        color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

        def dfs(nid: str) -> None:
            color[nid] = 1
            node = nodes_map[nid]
            ups = node.origin.input_node_ids() if isinstance(node.origin, Derivation) else ()
            for up in ups:
                if up not in nodes_map:
                    raise MissingNodeError(f"Node `{nid}` references missing upstream node `{up}`")
                state = color.get(up, 0)
                if state == 1:
                    raise CycleError(f"Cycle detected involving `{nid}` -> `{up}`")
                if state == 0:
                    dfs(up)
            for ref in extract_structural_refs(node.kind, node.payload):
                if ref not in nodes_map:
                    continue
                state = color.get(ref, 0)
                if state == 1:
                    raise CycleError(f"Cycle detected involving structural ref `{nid}` -> `{ref}`")
                if state == 0:
                    dfs(ref)
            color[nid] = 2

        for nid in nodes_map:
            if color.get(nid, 0) == 0:
                dfs(nid)

    def replace_node(
        self,
        old_id: str,
        new_id: str,
        *,
        delete_old: bool = False,
        exclude_ids: Sequence[str] = (),
    ) -> Node:
        """Atomically rewire all references from `old_id` to `new_id` (`Mutable -> Derived` or vice versa).

        Rewrites named tags, downstream structural payload references, downstream `Derivation.inputs`
        (preserving recorded `recipe_hash` so downstream consumers go `STALE` cleanly), and `ThawOrigin`s.
        Validates matching node `kind` and acyclicity BEFORE mutating any state (zero partial mutation).
        Pass `exclude_ids` to leave specific nodes (e.g. a newly derived wrapper whose own input is
        `old_id`) pointing to `old_id` while rewiring all external tags and consumers onto `new_id`.
        """
        old_node = self.get(old_id)
        new_node = self.get(new_id)
        if old_node.kind != new_node.kind:
            raise PayloadValidationError(
                f"Cannot replace `{old_id}` (kind `{old_node.kind}`) with `{new_id}` (kind `{new_node.kind}`)"
            )
        if old_id == new_id:
            return new_node

        excluded = set(exclude_ids)
        candidate_nodes: dict[str, Node] = dict(self._nodes)
        candidate_tags: dict[str, str] = {
            t: (new_id if target == old_id else target) for t, target in self._tags.items()
        }
        any_changed = candidate_tags != self._tags

        for nid, node in self._nodes.items():
            if nid == old_id or nid in excluded:
                continue
            new_payload, payload_changed = rewrite_structural_refs(node.kind, node.payload, old_id, new_id)
            norm_payload = (
                self._registry.validate_and_normalize(node.kind, new_payload)
                if payload_changed
                else node.payload
            )
            new_hash = compute_content_hash(node.kind, norm_payload) if payload_changed else node.content_hash

            new_origin = node.origin
            origin_changed = False
            if isinstance(node.origin, Derivation):
                if old_id in node.origin.input_node_ids():
                    rewritten_inputs = {
                        slot: tuple(new_id if x == old_id else x for x in ids)
                        for slot, ids in node.origin.inputs.items()
                    }
                    # Intentionally keep `recipe_hash` and `invocation_hash` untouched so downstream
                    # derived nodes flip `is_stale()` automatically if effective content changed!
                    new_origin = Derivation(
                        command=node.origin.command,
                        inputs=rewritten_inputs,
                        output_key=node.origin.output_key,
                        params=deepcopy(node.origin.params),
                        recipe_hash=node.origin.recipe_hash,
                        invocation_hash=node.origin.invocation_hash,
                    )
                    origin_changed = True
            elif isinstance(node.origin, ThawOrigin) and node.origin.source_node_id == old_id:
                new_origin = ThawOrigin(
                    source_node_id=new_id,
                    source_content_hash=node.origin.source_content_hash,
                    source_recipe_hash=node.origin.source_recipe_hash,
                )
                origin_changed = True

            if payload_changed or origin_changed:
                candidate_nodes[nid] = Node(
                    id=node.id,
                    kind=node.kind,
                    payload=norm_payload,
                    content_hash=new_hash,
                    origin=new_origin,
                    name=node.name,
                    label=node.label,
                    metadata=deepcopy(node.metadata),
                )
                any_changed = True

        # Atomic cycle check BEFORE touching live graph state
        self._validate_acyclic_map(candidate_nodes)

        if delete_old and old_id in candidate_nodes:
            still_referenced = any(
                old_id == t_id for t_id in candidate_tags.values()
            ) or any(
                (isinstance(n.origin, Derivation) and old_id in n.origin.input_node_ids())
                or (old_id in extract_structural_refs(n.kind, n.payload))
                for oid, n in candidate_nodes.items()
                if oid != old_id
            )
            if not still_referenced:
                candidate_nodes.pop(old_id, None)
                any_changed = True

        if not any_changed:
            return new_node

        self._push_undo()
        self._nodes = candidate_nodes
        self._tags = candidate_tags
        return self._nodes[new_id]

    # ------------------------------------------------------------------
    # Source (editable) nodes
    # ------------------------------------------------------------------

    def _infer_missing_auto_durations(self, kind: str, payload: Any) -> Any:
        """Infer omitted `duration_beats` on `track`/`phrase` automations from the referenced `curve` span."""
        if kind not in ("track", "phrase") or not isinstance(payload, Mapping):
            return payload
        raw_autos = payload.get("automations")
        if not isinstance(raw_autos, list) or not raw_autos:
            return payload
        needs_fix = any(
            isinstance(a, Mapping) and (a.get("duration_beats") is None) and str(a.get("curve_node_id") or "") in self._nodes
            for a in raw_autos
        )
        if not needs_fix:
            return payload
        out_pl = dict(payload)
        out_autos: list[Any] = []
        for a in raw_autos:
            if isinstance(a, Mapping) and a.get("duration_beats") is None:
                cid = str(a.get("curve_node_id") or "")
                cv = self._nodes.get(cid)
                if cv is not None and cv.kind == "curve":
                    pts = cv.payload.get("points") or ()
                    max_b = max((Decimal(str(pt.get("beat", 0))) for pt in pts if isinstance(pt, Mapping)), default=Decimal("4"))
                    ac = dict(a)
                    ac["duration_beats"] = max(Decimal("4"), max_b)
                    out_autos.append(ac)
                    continue
            out_autos.append(a)
        out_pl["automations"] = out_autos
        return out_pl

    def create_node(
        self,
        kind: str,
        payload: Any,
        *,
        node_id: str | None = None,
        name: str = "",
        label: str = "",
        metadata: Mapping[str, Any] | None = None,
        _record_undo: bool = True,
        _recorded_input_hashes: Mapping[str, Sequence[str]] | None = None,
    ) -> Node:
        """Create a new editable source node (`origin=None`)."""
        norm_payload = self._registry.validate_and_normalize(kind, self._infer_missing_auto_durations(kind, payload))
        nid = node_id.strip() if node_id is not None else self._next_id(kind)
        if not nid:
            raise ValueError("node_id must not be empty")
        if nid in self._nodes:
            raise DuplicateNodeError(f"Node `{nid}` already exists")
        refs = [r for r in extract_structural_refs(kind, norm_payload) if r in self._nodes or r == nid]
        if refs:
            self._assert_no_cycle(nid, refs)
        node = Node(
            id=nid,
            kind=kind,
            payload=norm_payload,
            content_hash=compute_content_hash(kind, norm_payload),
            origin=None,
            name=name.strip(),
            label=label,
            metadata=deepcopy(dict(metadata or {})),
        )
        if _record_undo:
            self._push_undo()
        self._nodes[nid] = node
        return node

    def update_node(
        self,
        node_id: str,
        payload: Any,
        *,
        name: str | None = None,
        label: str | None = None,
    ) -> Node:
        """Update an editable (source or thawed) node.

        Raises `ImmutableNodeError` if `node_id` is a derived node.
        Raises `CycleError` if new structural refs introduce a cycle (e.g. `Board A -> Board B -> Board A`).
        Returns the existing node without pushing an undo step if canonical content is unchanged.
        """
        existing = self.get(node_id)
        if existing.is_immutable:
            raise ImmutableNodeError(
                f"Derived node `{node_id}` is immutable; call `thaw({node_id!r})` to create an editable copy."
            )
        norm_payload = self._registry.validate_and_normalize(
            existing.kind, self._infer_missing_auto_durations(existing.kind, payload)
        )
        refs = [r for r in extract_structural_refs(existing.kind, norm_payload) if r in self._nodes or r == node_id]
        if refs:
            self._assert_no_cycle(node_id, refs)
        new_hash = compute_content_hash(existing.kind, norm_payload)
        new_name = existing.name if name is None else name.strip()
        new_label = existing.label if label is None else label
        if new_hash == existing.content_hash and new_name == existing.name and new_label == existing.label:
            return existing

        updated = Node(
            id=existing.id,
            kind=existing.kind,
            payload=norm_payload,
            content_hash=new_hash,
            origin=existing.origin,
            name=new_name,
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
            name=existing.name,
            label=existing.label,
            metadata=new_meta,
        )
        self._push_undo()
        self._nodes[node_id] = updated
        return updated

    def delete_node(self, node_id: str, *, cascade: bool = False) -> tuple[str, ...]:
        """Delete `node_id` (and optionally all transitive downstream derived dependents) as one undoable step.

        Raises `NodeInUseError` if downstream derived nodes depend on `node_id` and `cascade=False`.
        Automatically unbinds any Named DAG Tags pointing to deleted nodes AND garbage-collects any
        **unnamed** (`is_named == False`) private nodes that become orphaned by the deletion (while
        preserving all named shared nodes).
        Returns the tuple of deleted node IDs.
        """
        self.get(node_id)
        deps = self.downstream(node_id, recursive=True)
        if deps and not cascade:
            raise NodeInUseError(
                f"Cannot delete node `{node_id}`: {len(deps)} downstream node(s) depend on it "
                f"({', '.join(deps[:5])}). Pass cascade=True to delete them together."
            )
        to_delete: list[str] = [node_id, *deps]
        del_set: set[str] = set(to_delete)

        # Collect unnamed private nodes that were structurally referenced by deleted nodes and now have 0 owners
        tagged_targets = {target for target in self._tags.values() if target not in del_set}
        candidates: list[str] = []
        for nid in to_delete:
            n = self._nodes.get(nid)
            if n is not None:
                candidates.extend(self._direct_structural_refs(n))

        changed = True
        while changed:
            changed = False
            for cand in list(candidates):
                if cand in del_set or cand not in self._nodes:
                    continue
                c_node = self._nodes[cand]
                if c_node.is_named or cand in tagged_targets:
                    continue
                # Check if any surviving node still depends on `cand`
                still_used = any(
                    cand in self._direct_dependency_ids(other)
                    for oid, other in self._nodes.items()
                    if oid not in del_set and oid != cand
                )
                if not still_used:
                    del_set.add(cand)
                    to_delete.append(cand)
                    candidates.extend(self._direct_structural_refs(c_node))
                    changed = True

        self._push_undo()
        for nid in to_delete:
            self._nodes.pop(nid, None)
        for tag in [t for t, target in self._tags.items() if target in del_set]:
            del self._tags[tag]
        return tuple(to_delete)

    def topological_order(self, node_ids: Sequence[str] | None = None) -> tuple[str, ...]:
        """Return `node_ids` (or all nodes) ordered upstream-before-downstream across derivations & structural refs."""
        subset = set(self._nodes.keys()) if node_ids is None else {self.get(nid).id for nid in node_ids}
        visited: set[str] = set()
        order: list[str] = []

        def dfs(nid: str) -> None:
            if nid in visited:
                return
            visited.add(nid)
            node = self._nodes[nid]
            for up in self._direct_dependency_ids(node):
                if up not in visited and up in self._nodes:
                    dfs(up)
            if nid in subset:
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
                hashes.append(self.effective_content_hash(nid))
            resolved[slot] = hashes
        return resolved

    def _validate_vocal_lyrics_contract(
        self,
        output_kind: str,
        norm_inputs: Mapping[str, tuple[str, ...]],
        *,
        payload: Mapping[str, Any] | None = None,
    ) -> None:
        """INV-6: Vocal realizations MUST have canonical non-empty lyrics from an upstream Phrase or Text node.

        Unrendered `pending=True` placeholders with empty `audio_sha256` are exempt until materialized.
        """
        if output_kind != "realization":
            return
        if isinstance(payload, Mapping) and bool(payload.get("pending", False)) and not str(payload.get("audio_sha256", "")):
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
                lyr_nid = node.payload.get("lyrics_node_id")
                if lyr_nid and str(lyr_nid) in self._nodes:
                    lyr_node = self._nodes[str(lyr_nid)]
                    if lyr_node.kind == "text" and str(lyr_node.payload.get("value", "")).strip():
                        return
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
        name: str = "",
        label: str = "",
        metadata: Mapping[str, Any] | None = None,
        _record_undo: bool = True,
        _recorded_input_hashes: Mapping[str, Sequence[str]] | None = None,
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
        hash_basis = (
            {k: tuple(v) for k, v in _recorded_input_hashes.items()}
            if _recorded_input_hashes is not None
            else resolved_hashes
        )
        norm_params = normalize_json_value(dict(params or {}))
        norm_payload = self._registry.validate_and_normalize(kind, payload)
        self._validate_vocal_lyrics_contract(kind, norm_inputs, payload=norm_payload)

        inv_hash = compute_invocation_hash(command, hash_basis, norm_params)
        rec_hash = compute_recipe_hash(command, hash_basis, output_key, norm_params)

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
            name=name.strip(),
            label=label,
            metadata=deepcopy(dict(metadata or {})),
        )
        if _record_undo:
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
        names: Mapping[str, str] | None = None,
        labels: Mapping[str, str] | None = None,
        metadata_by_key: Mapping[str, Mapping[str, Any]] | None = None,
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
            self._validate_vocal_lyrics_contract(kind, norm_inputs, payload=norm_payload)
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
        nms = dict(names or {})
        lbls = dict(labels or {})
        metas = dict(metadata_by_key or {})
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
                name=str(nms.get(out_key, "")).strip(),
                label=lbls.get(out_key, ""),
                metadata=deepcopy(dict(metas.get(out_key) or {})),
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

    def snapshot_derivation_hashes(
        self,
        node_id: str,
        *,
        command: str | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[str, str]:
        """Return `(recipe_hash, invocation_hash)` computed from current upstream hashes (`SPEC-023`/`BUG-046`)."""
        existing = self.get(node_id)
        if not isinstance(existing.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node")
        eff_cmd = str(command) if command is not None else existing.origin.command
        eff_params = normalize_json_value(dict(params)) if params is not None else existing.origin.params
        resolved_hashes = self._resolve_input_hashes(existing.origin.inputs)
        new_inv = compute_invocation_hash(eff_cmd, resolved_hashes, eff_params)
        new_rec = compute_recipe_hash(
            eff_cmd, resolved_hashes, existing.origin.output_key, eff_params
        )
        return new_rec, new_inv

    def recompute_stale(
        self,
        node_id: str,
        new_payload: Any,
        *,
        recipe_hash: str | None = None,
        invocation_hash: str | None = None,
        new_command: str | None = None,
        new_params: Mapping[str, Any] | None = None,
        record_undo: bool = True,
    ) -> Node:
        """Re-materialize a stale derived node in place with updated upstream hashes.

        Idempotent no-op if the node is not stale. Raises `ValueError` if not a derived node.
        When `recipe_hash` and `invocation_hash` are provided (e.g., from an async pre-compute
        snapshot in `SPEC-023`), those exact hashes are recorded so concurrent upstream edits
        during background compute preserve accurate staleness. Optional `new_command`/`new_params`
        allow an in-place engine switch when an upstream `voice` changes `engine_id` (`BUG-046`).
        """
        existing = self.get(node_id)
        if not isinstance(existing.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node")
        if not self.is_stale(node_id):
            return existing
        norm_payload = self._registry.validate_and_normalize(existing.kind, new_payload)
        self._validate_vocal_lyrics_contract(existing.kind, existing.origin.inputs, payload=norm_payload)
        eff_cmd = str(new_command) if new_command is not None else existing.origin.command
        eff_params = (
            normalize_json_value(dict(new_params))
            if new_params is not None
            else deepcopy(existing.origin.params)
        )
        if recipe_hash is not None and invocation_hash is not None:
            new_rec = str(recipe_hash)
            new_inv = str(invocation_hash)
        else:
            new_rec, new_inv = self.snapshot_derivation_hashes(
                node_id, command=eff_cmd, params=eff_params
            )
        refreshed = Node(
            id=existing.id,
            kind=existing.kind,
            payload=norm_payload,
            content_hash=compute_content_hash(existing.kind, norm_payload),
            origin=Derivation(
                command=eff_cmd,
                inputs=existing.origin.inputs,
                output_key=existing.origin.output_key,
                params=eff_params,
                recipe_hash=new_rec,
                invocation_hash=new_inv,
            ),
            name=existing.name,
            label=existing.label,
            metadata=deepcopy(existing.metadata),
        )
        if record_undo:
            self._push_undo()
        else:
            self._invalidate_caches()
        self._nodes[node_id] = refreshed
        return refreshed

    def update_derivation_in_place(
        self,
        node_id: str,
        new_payload: Any,
        *,
        new_params: Mapping[str, Any] | None = None,
        new_inputs: Mapping[str, str | Sequence[str]] | None = None,
        new_label: str | None = None,
        record_undo: bool = True,
    ) -> Node:
        """Edit a derived node's recipe params/inputs and re-materialize it in place (`SPEC-034`).

        Preserves `node_id` (and all downstream wiring), validates acyclicity when `new_inputs`
        changes, updates auto-generated labels when not explicitly renamed, and records 1 atomic
        Undo step. Raises `ValueError` for non-derived nodes and `CycleError` on cyclic inputs.
        """
        existing = self.get(node_id)
        if not isinstance(existing.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node and cannot edit derivation params")

        eff_inputs = normalize_inputs(new_inputs) if new_inputs is not None else existing.origin.inputs
        if new_inputs is not None:
            all_up = [uid for ids in eff_inputs.values() for uid in ids]
            self._assert_no_cycle(node_id, all_up)
        eff_params = (
            normalize_json_value(dict(new_params))
            if new_params is not None
            else deepcopy(existing.origin.params)
        )
        norm_payload = self._registry.validate_and_normalize(existing.kind, new_payload)
        self._validate_vocal_lyrics_contract(existing.kind, eff_inputs, payload=norm_payload)

        resolved_hashes = self._resolve_input_hashes(eff_inputs)
        eff_cmd = existing.origin.command
        new_inv = compute_invocation_hash(eff_cmd, resolved_hashes, eff_params)
        new_rec = compute_recipe_hash(eff_cmd, resolved_hashes, existing.origin.output_key, eff_params)

        old_auto = self._compute_derived_auto_label(existing)
        eff_name = existing.name
        eff_label = existing.label
        if new_label is not None:
            if not existing.name or (old_auto and existing.name == old_auto):
                eff_name = new_label if existing.name else ""
                eff_label = new_label

        updated = Node(
            id=existing.id,
            kind=existing.kind,
            payload=norm_payload,
            content_hash=compute_content_hash(existing.kind, norm_payload),
            origin=Derivation(
                command=eff_cmd,
                inputs=eff_inputs,
                output_key=existing.origin.output_key,
                params=eff_params,
                recipe_hash=new_rec,
                invocation_hash=new_inv,
            ),
            name=eff_name,
            label=eff_label,
            metadata=deepcopy(existing.metadata),
        )
        if record_undo:
            self._push_undo()
        else:
            self._invalidate_caches()
        self._nodes[node_id] = updated
        return updated

    def rewire_derivation_input(
        self,
        node_id: str,
        input_key: str,
        new_input_ids: Sequence[str],
        *,
        new_command: str | None = None,
        new_params: Mapping[str, Any] | None = None,
        record_undo: bool = True,
    ) -> Node:
        """Rewire one derivation input slot in-place (e.g. `take.set_voice` — `SPEC-043`).

        Preserves `node_id` and all downstream wiring, validates acyclicity and input existence,
        clears `invocation_hash` so `is_stale(node_id)` turns `True` until recomputed, and refreshes
        the node's auto-generated name/label when not explicitly customized by the user.
        """
        existing = self.get(node_id)
        if not isinstance(existing.origin, Derivation):
            raise ValueError(f"Node `{node_id}` is not a derived node and cannot rewire inputs")
        key = str(input_key or "").strip()
        if not key:
            raise ValueError("`input_key` must be non-empty")
        ids_tuple = tuple(str(x).strip() for x in new_input_ids if str(x).strip())
        if not ids_tuple:
            raise ValueError(f"Rewiring `{key}` requires at least one target node id")
        for uid in ids_tuple:
            if uid not in self._nodes:
                raise MissingNodeError(f"Input slot `{key}` references missing node `{uid}`")

        new_inputs = dict(existing.origin.inputs)
        new_inputs[key] = ids_tuple
        norm_inputs = normalize_inputs(new_inputs)
        all_up = [uid for ids in norm_inputs.values() for uid in ids]
        self._assert_no_cycle(node_id, all_up)
        self._validate_vocal_lyrics_contract(existing.kind, norm_inputs)

        eff_cmd = str(new_command).strip() if new_command else existing.origin.command
        eff_params = (
            normalize_json_value(dict(new_params))
            if new_params is not None
            else deepcopy(existing.origin.params)
        )
        old_auto = self._compute_derived_auto_label(existing)

        rewired = Node(
            id=existing.id,
            kind=existing.kind,
            payload=deepcopy(existing.payload),
            content_hash=existing.content_hash,
            origin=Derivation(
                command=eff_cmd,
                inputs=norm_inputs,
                output_key=existing.origin.output_key,
                params=eff_params,
                recipe_hash="",
                invocation_hash="",
            ),
            name=existing.name,
            label=existing.label,
            metadata=deepcopy(existing.metadata),
        )
        new_auto = self._compute_derived_auto_label(rewired)
        if new_auto and (not existing.name or (old_auto and existing.name == old_auto)):
            rewired = Node(
                id=rewired.id,
                kind=rewired.kind,
                payload=rewired.payload,
                content_hash=rewired.content_hash,
                origin=rewired.origin,
                name=new_auto if existing.name else "",
                label=new_auto,
                metadata=rewired.metadata,
            )

        if record_undo:
            self._push_undo()
        else:
            self._invalidate_caches()
        self._nodes[node_id] = rewired
        return rewired

    # ------------------------------------------------------------------
    # Thaw (editable copy with detachable ThawOrigin)
    # ------------------------------------------------------------------

    def thaw(
        self,
        source_node_id: str,
        *,
        new_node_id: str | None = None,
        name: str = "",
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
            name=name.strip(),
            label=(f"{src.label} (editable)" if src.label else "") if label is None else label,
            metadata=deepcopy(src.metadata),
        )
        self._push_undo()
        self._nodes[nid] = copy_node
        return copy_node

    def duplicate_node(
        self,
        source_node_id: str,
        *,
        name: str | None = None,
        label: str | None = None,
    ) -> Node:
        """Clone ANY node into a fresh independent copy in 1 atomic Undo step (`SPEC-082` / `WRK-084`).

        Clones private sub-nodes (`curve` automations on `phrase`/`track`; `gain`/`pan`/`fx_chain`/send
        decimals on `mix_channel`/`mix_board`) so editing the copy never mutates the original.
        Preserves `Derivation("phrase.arrange", ...)` for Motif Boards so copies stay native in `ƒ Lab`.
        """
        src = self.get(source_node_id)

        # Collision-free `(Copy)` / `(Copy 2)` naming
        base_disp = (src.name or src.label or (str(src.payload.get("name", "")) if isinstance(src.payload, dict) else "") or src.id).strip()
        import re as _re

        base_clean = _re.sub(r"\s*\(Copy(?:\s+\d+)?\)\s*$", "", base_disp).strip() or src.id
        if name is not None and name.strip():
            new_name = name.strip()
        else:
            existing_names = {
                (n.name or n.label or (str(n.payload.get("name", "")) if isinstance(n.payload, dict) else "")).strip().lower()
                for n in self._nodes.values()
                if n.kind == src.kind
            }
            cand = f"{base_clean} (Copy)"
            idx = 2
            while cand.lower() in existing_names:
                cand = f"{base_clean} (Copy {idx})"
                idx += 1
            new_name = cand
        new_label = label.strip() if (label is not None and label.strip()) else new_name

        # Snapshot once BEFORE creating any cloned helper sub-nodes or the target node -> 1-step Undo!
        self._push_undo()

        def _clone_subnode(ref_id: Any, *, sub_name: str = "") -> str | None:
            rid = str(ref_id or "").strip()
            if not rid or rid not in self._nodes:
                return None
            sn = self._nodes[rid]
            sp = deepcopy(sn.payload)
            s_nm = sub_name or (f"{sn.name} (Copy)" if sn.name else "")
            if isinstance(sp, dict) and "name" in sp and s_nm:
                sp["name"] = s_nm
            norm_sp = self._registry.validate_and_normalize(sn.kind, self._infer_missing_auto_durations(sn.kind, sp))
            new_sid = self._next_id(sn.kind)
            self._nodes[new_sid] = Node(
                id=new_sid,
                kind=sn.kind,
                payload=norm_sp,
                content_hash=compute_content_hash(sn.kind, norm_sp),
                origin=None,
                name=s_nm,
                label=s_nm or sn.label,
                metadata=deepcopy(sn.metadata),
            )
            return new_sid

        new_payload = deepcopy(src.payload)
        if isinstance(new_payload, dict) and "name" in new_payload:
            new_payload["name"] = new_name

        if src.kind == "phrase" and isinstance(new_payload, dict):
            autos = new_payload.get("automations")
            if isinstance(autos, list):
                for a in autos:
                    if isinstance(a, dict) and a.get("curve_node_id"):
                        cid = _clone_subnode(a.get("curve_node_id"))
                        if cid:
                            a["curve_node_id"] = cid
        elif src.kind == "track" and isinstance(new_payload, dict):
            autos = new_payload.get("automations")
            if isinstance(autos, list):
                for a in autos:
                    if isinstance(a, dict) and a.get("curve_node_id"):
                        cid = _clone_subnode(a.get("curve_node_id"))
                        if cid:
                            a["curve_node_id"] = cid
        elif src.kind == "mix_channel" and isinstance(new_payload, dict):
            for field in ("gain_node_id", "pan_node_id", "fx_chain_node_id"):
                if new_payload.get(field):
                    cid = _clone_subnode(new_payload.get(field))
                    if cid:
                        new_payload[field] = cid
            if isinstance(new_payload.get("sends"), list):
                for sd in new_payload["sends"]:
                    if isinstance(sd, dict) and sd.get("level_node_id"):
                        cid = _clone_subnode(sd.get("level_node_id"))
                        if cid:
                            sd["level_node_id"] = cid
        elif src.kind == "mix_board" and isinstance(new_payload, dict):
            for field in ("gain_node_id", "target_lufs_node_id", "fx_chain_node_id"):
                if new_payload.get(field):
                    cid = _clone_subnode(new_payload.get(field))
                    if cid:
                        new_payload[field] = cid

        norm_payload = self._registry.validate_and_normalize(src.kind, self._infer_missing_auto_durations(src.kind, new_payload))
        nid = self._next_id(src.kind)
        new_meta = deepcopy(src.metadata)
        for k in list(new_meta.keys()):
            if str(k).startswith("thaw_"):
                new_meta.pop(k, None)

        new_origin: Derivation | ThawOrigin | None = None
        if isinstance(src.origin, Derivation) and src.origin.command == "phrase.arrange":
            new_origin = Derivation(
                command=src.origin.command,
                inputs={k: tuple(v) for k, v in src.origin.inputs.items()},
                output_key=src.origin.output_key,
                params=deepcopy(src.origin.params),
                recipe_hash=src.origin.recipe_hash,
                invocation_hash=src.origin.invocation_hash,
            )

        dup_node = Node(
            id=nid,
            kind=src.kind,
            payload=norm_payload,
            content_hash=compute_content_hash(src.kind, norm_payload),
            origin=new_origin,
            name=new_name,
            label=new_label,
            metadata=new_meta,
        )
        self._nodes[nid] = dup_node
        self._invalidate_caches()
        return dup_node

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
            name=node.name,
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
        node = self.get(node_id)
        if not isinstance(node.origin, Derivation):
            return False
        self._ensure_read_cache()
        if node_id in self._stale_cache:
            return self._stale_cache[node_id]
        memo: dict[str, bool] = {}

        def _has_stale(nid: str) -> bool:
            if nid in self._stale_cache:
                return self._stale_cache[nid]
            if nid in memo:
                return memo[nid]
            cur = self._nodes.get(nid)
            if cur is None:
                memo[nid] = True
                return True
            if isinstance(cur.origin, Derivation):
                if cur.kind == "realization" and bool(cur.payload.get("pending", False)):
                    memo[nid] = True
                    self._stale_cache[nid] = True
                    return True
                for up_id in cur.origin.input_node_ids():
                    if up_id not in self._nodes or _has_stale(up_id):
                        memo[nid] = True
                        self._stale_cache[nid] = True
                        return True
                expected = self.compute_current_recipe_hash(nid)
                stale = expected != cur.origin.recipe_hash
                memo[nid] = stale
                self._stale_cache[nid] = stale
                return stale
            # Editable node: check whether any structurally referenced derived node is stale
            for ref_id in self._direct_structural_refs(cur):
                if _has_stale(ref_id):
                    memo[nid] = True
                    return True
            memo[nid] = False
            return False

        res = _has_stale(node_id)
        self._stale_cache[node_id] = res
        return res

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
        self._invalidate_caches()
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append((dict(self._nodes), dict(self._tags), self._counter))
        self._nodes, self._tags, self._counter = self._redo_stack.pop()
        self._invalidate_caches()
        return True

    def apply_external_snapshot(
        self,
        incoming: "ProvenanceGraph",
        *,
        record_undo: bool = True,
    ) -> ExternalSyncDiff:
        """Atomically swap graph contents from an externally reloaded `ProvenanceGraph` (`SPEC-030`).

        Preserves Python object identity, bumps `version` in `O(1)`, and optionally pushes the
        prior snapshot onto `_undo_stack` so `Ctrl+Z` can undo an external edit. Identical graph
        states are a complete no-op (`has_changes == False`, zero undo churn).
        """
        old_ids = set(self._nodes.keys())
        new_ids = set(incoming._nodes.keys())
        added = tuple(sorted(new_ids - old_ids))
        removed = tuple(sorted(old_ids - new_ids))
        updated_list: list[str] = []
        for nid in sorted(old_ids & new_ids):
            old_n = self._nodes[nid]
            new_n = incoming._nodes[nid]
            if (
                old_n.content_hash != new_n.content_hash
                or old_n.name != new_n.name
                or old_n.label != new_n.label
                or old_n.origin != new_n.origin
                or old_n.metadata != new_n.metadata
            ):
                updated_list.append(nid)
        tags_changed = tuple(
            sorted(
                t
                for t in (set(self._tags.keys()) | set(incoming._tags.keys()))
                if self._tags.get(t) != incoming._tags.get(t)
            )
        )
        diff = ExternalSyncDiff(
            added=added,
            updated=tuple(updated_list),
            removed=removed,
            tags_changed=tags_changed,
        )
        if not diff.has_changes:
            return diff
        if record_undo:
            self._push_undo()
        else:
            self._invalidate_caches()
        self._nodes = dict(incoming._nodes)
        self._tags = dict(incoming._tags)
        self._counter = max(self._counter, incoming._counter)
        return diff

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

    @property
    def migration_history(self) -> tuple[str, ...]:
        """Migration steps applied when loading this graph (empty for native current-schema files)."""
        return self._migration_history

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        registry: NodeKindRegistry | None = None,
        migrations: Mapping[str, MigrationStep] | None = None,
    ) -> "ProvenanceGraph":
        migrated, applied = migrate_graph_dict(data, migrations=migrations)
        graph = cls(registry=registry)
        graph._migration_history = tuple(applied)
        graph._counter = int(migrated.get("counter", 0))
        raw_nodes = migrated.get("nodes") or []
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
                name=node.name,
                label=node.label,
                metadata=deepcopy(node.metadata),
            )
        graph.validate_acyclic()
        raw_tags = migrated.get("tags") or {}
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
        migrations: Mapping[str, MigrationStep] | None = None,
    ) -> "ProvenanceGraph":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw, registry=registry, migrations=migrations)
