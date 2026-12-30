"""ProvenanceGraph lifecycle, thaw/duplicate, staleness, undo/redo & persistence mixin (`WRK-107`)."""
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
    ImmutableNodeError,
    InvalidThawError,
    MissingNodeError,
    SchemaVersionError,
)
from .hashing import normalize_json_value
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


class ProvenanceGraphOpsMixin:
    """Extracted ProvenanceGraph operations (`update_derivation_in_place`, `rewire`, `thaw`, `duplicate`, staleness, undo/redo, JSON I/O)."""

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
        if src.kind == "phrase" and isinstance(src.origin, Derivation) and src.origin.command.startswith("phrase."):
            new_inputs = {k: tuple(v) for k, v in src.origin.inputs.items()}
            # Isolate private recipe sub-nodes (`progression` text on `phrase.chords`; `k`/`n`/`rot` decimals on `phrase.euclidean`)
            # so editing the duplicated procedural phrase never mutates the original (`BUG-135`)!
            if src.origin.command == "phrase.chords" and "progression" in new_inputs:
                cloned_p = tuple(
                    cid for old_id in new_inputs["progression"] if (cid := _clone_subnode(old_id)) is not None
                )
                if cloned_p:
                    new_inputs["progression"] = cloned_p
            elif src.origin.command == "phrase.euclidean":
                for ek in ("k", "n", "rot"):
                    if ek in new_inputs:
                        cloned_e = tuple(
                            cid for old_id in new_inputs[ek] if (cid := _clone_subnode(old_id)) is not None
                        )
                        if cloned_e:
                            new_inputs[ek] = cloned_e
            new_params = deepcopy(src.origin.params)
            try:
                resolved_hashes = self._resolve_input_hashes(new_inputs)
                r_hash = compute_recipe_hash(src.origin.command, resolved_hashes, src.origin.output_key, new_params)
            except Exception:
                r_hash = src.origin.recipe_hash
            new_origin = Derivation(
                command=src.origin.command,
                inputs=new_inputs,
                output_key=src.origin.output_key,
                params=new_params,
                recipe_hash=r_hash,
                invocation_hash=src.origin.invocation_hash,
            )
        elif src.kind == "phrase" and isinstance(src.origin, ThawOrigin):
            new_origin = ThawOrigin(
                source_node_id=src.origin.source_node_id,
                source_content_hash=src.origin.source_content_hash,
                source_command=src.origin.source_command,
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
        from .graph import ExternalSyncDiff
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
        from .graph import SCHEMA_VERSION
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
        from .graph import migrate_graph_dict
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
