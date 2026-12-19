"""Immutable data models for Super Studio's Provenance-First DAG (`core/models.py`)."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Sequence

from .hashing import canonicalize_value, normalize_json_value, sha256_hex


def normalize_inputs(inputs: Mapping[str, str | Sequence[str]]) -> dict[str, tuple[str, ...]]:
    """Normalize named input slots into `{slot: (node_id, ...)}` with sorted keys."""
    out: dict[str, tuple[str, ...]] = {}
    for slot in sorted(inputs.keys()):
        if not isinstance(slot, str) or not slot.strip():
            raise ValueError(f"Input slot name must be a non-empty string, got {slot!r}")
        raw = inputs[slot]
        if isinstance(raw, str):
            out[slot] = (raw,)
        else:
            ids = tuple(str(item) for item in raw)
            out[slot] = ids
    return out


def compute_invocation_hash(
    command: str,
    resolved_input_hashes: Mapping[str, Sequence[str]],
    params: Mapping[str, Any],
) -> str:
    """Compute the deterministic hash of a command invocation (shared across multi-output siblings)."""
    return sha256_hex(
        {
            "command": command,
            "inputs": {k: list(resolved_input_hashes[k]) for k in sorted(resolved_input_hashes.keys())},
            "params": canonicalize_value(dict(params)),
        }
    )


def compute_recipe_hash(
    command: str,
    resolved_input_hashes: Mapping[str, Sequence[str]],
    output_key: str,
    params: Mapping[str, Any],
) -> str:
    """Compute the deterministic recipe hash uniquely identifying one derived output."""
    return sha256_hex(
        {
            "command": command,
            "inputs": {k: list(resolved_input_hashes[k]) for k in sorted(resolved_input_hashes.keys())},
            "output_key": output_key,
            "params": canonicalize_value(dict(params)),
        }
    )


def compute_content_hash(kind: str, payload: Mapping[str, Any]) -> str:
    """Compute the semantic content hash of a node (independent of UI metadata or node ID)."""
    return sha256_hex({"kind": kind, "payload": dict(payload)})


@dataclass(frozen=True)
class Derivation:
    """Immutable provenance of a node produced by running a command on upstream nodes."""

    command: str
    inputs: dict[str, tuple[str, ...]]
    output_key: str
    params: dict[str, Any]
    recipe_hash: str
    invocation_hash: str

    def input_node_ids(self) -> tuple[str, ...]:
        """Return all unique referenced upstream node IDs in deterministic order."""
        seen: set[str] = set()
        ordered: list[str] = []
        for slot in sorted(self.inputs.keys()):
            for nid in self.inputs[slot]:
                if nid not in seen:
                    seen.add(nid)
                    ordered.append(nid)
        return tuple(ordered)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "derivation",
            "command": self.command,
            "inputs": {k: list(v) for k, v in sorted(self.inputs.items())},
            "output_key": self.output_key,
            "params": deepcopy(self.params),
            "recipe_hash": self.recipe_hash,
            "invocation_hash": self.invocation_hash,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Derivation":
        return cls(
            command=str(data["command"]),
            inputs=normalize_inputs(data.get("inputs") or {}),
            output_key=str(data.get("output_key", "out")),
            params=normalize_json_value(dict(data.get("params") or {})),
            recipe_hash=str(data["recipe_hash"]),
            invocation_hash=str(data["invocation_hash"]),
        )


@dataclass(frozen=True)
class ThawOrigin:
    """Detachable lineage link on an editable copy thawed from an existing node."""

    source_node_id: str
    source_content_hash: str
    source_recipe_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "thaw",
            "source_node_id": self.source_node_id,
            "source_content_hash": self.source_content_hash,
            "source_recipe_hash": self.source_recipe_hash,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ThawOrigin":
        return cls(
            source_node_id=str(data["source_node_id"]),
            source_content_hash=str(data["source_content_hash"]),
            source_recipe_hash=str(data["source_recipe_hash"]) if data.get("source_recipe_hash") is not None else None,
        )


Origin = Derivation | ThawOrigin | None


@dataclass(frozen=True)
class Node:
    """A single node in the Provenance-First DAG."""

    id: str
    kind: str
    payload: dict[str, Any]
    content_hash: str
    origin: Origin = None
    name: str = ""
    label: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_named(self) -> bool:
        """True iff the user gave this node a documentation name (making it visible & shareable)."""
        return bool(self.name.strip())

    @property
    def is_derived(self) -> bool:
        return isinstance(self.origin, Derivation)

    @property
    def is_immutable(self) -> bool:
        """Derived nodes are strictly immutable; call `graph.thaw(id)` to get an editable copy."""
        return self.is_derived

    @property
    def is_editable(self) -> bool:
        return not self.is_immutable

    @property
    def is_thawed(self) -> bool:
        return isinstance(self.origin, ThawOrigin)

    def payload_copy(self) -> dict[str, Any]:
        return deepcopy(self.payload)

    def as_decimal(self) -> Decimal:
        """Convenience accessor for `decimal` nodes."""
        if self.kind != "decimal":
            raise TypeError(f"Node `{self.id}` has kind `{self.kind}`, expected `decimal`")
        return Decimal(self.payload["value"])

    def as_text(self) -> str:
        """Convenience accessor for `text` nodes."""
        if self.kind != "text":
            raise TypeError(f"Node `{self.id}` has kind `{self.kind}`, expected `text`")
        return str(self.payload["value"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "payload": deepcopy(self.payload),
            "content_hash": self.content_hash,
            "origin": self.origin.to_dict() if self.origin is not None else None,
            "name": self.name,
            "label": self.label,
            "metadata": deepcopy(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Node":
        raw_origin = data.get("origin")
        origin: Origin = None
        if isinstance(raw_origin, Mapping):
            otype = raw_origin.get("type")
            if otype == "derivation":
                origin = Derivation.from_dict(raw_origin)
            elif otype == "thaw":
                origin = ThawOrigin.from_dict(raw_origin)
            else:
                raise ValueError(f"Unknown origin type: {otype!r}")
        return cls(
            id=str(data["id"]),
            kind=str(data["kind"]),
            payload=deepcopy(dict(data["payload"])),
            content_hash=str(data["content_hash"]),
            origin=origin,
            name=str(data.get("name", "")),
            label=str(data.get("label", "")),
            metadata=deepcopy(dict(data.get("metadata") or {})),
        )
