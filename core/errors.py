"""Typed domain exceptions for Super Studio's pure-Python Provenance-First DAG (`core/`)."""
from __future__ import annotations


class CoreError(Exception):
    """Base exception for all `core/` provenance graph errors."""


class CycleError(CoreError):
    """Raised when an operation would introduce a cycle into the provenance DAG."""


class MissingNodeError(CoreError):
    """Raised when referencing a node ID that does not exist in the graph."""


class DuplicateNodeError(CoreError):
    """Raised when creating a node with an ID that already exists in the graph."""


class NodeInUseError(CoreError):
    """Raised when deleting a node that still has downstream dependents without `cascade=True`."""


class ImmutableNodeError(CoreError):
    """Raised when attempting to mutate an immutable derived node directly.

    Call `graph.thaw(node_id)` to create an editable copy carrying a detachable `ThawOrigin`.
    """


class InvalidThawError(CoreError):
    """Raised when a thaw or detach-origin operation is invalid for the target node."""


class UnknownNodeKindError(CoreError):
    """Raised when creating or loading a node whose kind is not registered."""


class PayloadValidationError(CoreError):
    """Raised when a node payload violates its registered kind schema."""


class EmptyLyricsError(PayloadValidationError):
    """Raised when deriving a vocal realization without canonical lyrics."""


class OverlappingAutomationError(PayloadValidationError):
    """Raised when two automation curves on the same track overlap for the same `(channel, param)`."""


class SchemaVersionError(CoreError):
    """Raised when loading a serialized graph with an unsupported or unmigratable `schema_version`."""
