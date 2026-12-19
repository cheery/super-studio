"""Pure-Python Provenance-First Extensible DAG (`core/`).

Zero third-party, UI, or GPU/ML imports (enforced by `tools/gate.py` `G06-core-boundary`).
"""
from .errors import (
    CoreError,
    CycleError,
    DuplicateNodeError,
    EmptyLyricsError,
    ImmutableNodeError,
    InvalidThawError,
    MissingNodeError,
    NodeInUseError,
    OverlappingAutomationError,
    PayloadValidationError,
    UnknownNodeKindError,
)
from .graph import ProvenanceGraph, SCHEMA_VERSION
from .hashing import canonical_decimal_str, canonical_json, sha256_hex
from .kinds import KindSpec, NodeKindRegistry, default_kind_registry
from .models import (
    Derivation,
    Node,
    Origin,
    ThawOrigin,
    compute_content_hash,
    compute_invocation_hash,
    compute_recipe_hash,
)

__all__ = [
    "CoreError",
    "CycleError",
    "Derivation",
    "DuplicateNodeError",
    "EmptyLyricsError",
    "ImmutableNodeError",
    "InvalidThawError",
    "KindSpec",
    "MissingNodeError",
    "Node",
    "NodeInUseError",
    "NodeKindRegistry",
    "Origin",
    "OverlappingAutomationError",
    "PayloadValidationError",
    "ProvenanceGraph",
    "SCHEMA_VERSION",
    "ThawOrigin",
    "UnknownNodeKindError",
    "canonical_decimal_str",
    "canonical_json",
    "compute_content_hash",
    "compute_invocation_hash",
    "compute_recipe_hash",
    "default_kind_registry",
    "sha256_hex",
]
