"""Deterministic canonical serialization and SHA-256 hashing for `core/`."""
from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import PayloadValidationError


def canonical_decimal_str(value: Decimal | int | float | str) -> str:
    """Normalize a finite numeric value into a canonical non-scientific decimal string.

    Examples:
        `Decimal("120.00")` -> `"120"`
        `Decimal("0.8200")` -> `"0.82"`
        `Decimal("-0.0")`   -> `"0"`
        `120`               -> `"120"`
    """
    if isinstance(value, bool):
        raise PayloadValidationError(f"Boolean is not a valid Decimal value: {value!r}")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PayloadValidationError(f"Decimal value must be finite, got {value!r}")
        d = Decimal(str(value))
    elif isinstance(value, Decimal):
        d = value
    elif isinstance(value, (int, str)):
        raw = value.strip() if isinstance(value, str) else value
        try:
            d = Decimal(raw)
        except (InvalidOperation, ValueError) as exc:
            raise PayloadValidationError(f"Invalid Decimal value: {value!r}") from exc
    else:
        raise PayloadValidationError(f"Unsupported Decimal input type {type(value).__name__}: {value!r}")

    if not d.is_finite():
        raise PayloadValidationError(f"Decimal value must be finite, got {value!r}")
    if d == 0:
        return "0"

    d = d.normalize()
    sign, digits, exp = d.as_tuple()
    assert isinstance(exp, int)
    if exp >= 0:
        body = "".join(str(digit) for digit in digits) + ("0" * exp)
        return ("-" if sign else "") + body
    # exp < 0: fixed-point format without scientific notation
    return format(d, "f")


def normalize_json_value(value: Any) -> Any:
    """Recursively normalize arbitrary payload/param data into clean, JSON-native Python values.

    Preserves native ints/floats/strings/booleans/lists/dicts for ergonomics (never leaking
    internal hashing tags like `{"__type__": "decimal"}` into stored payloads), rejects
    non-finite floats/Decimals, and automatically unwraps any legacy tagged decimal dicts.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PayloadValidationError(f"Non-finite float is not allowed: {value!r}")
        return float(canonical_decimal_str(value))
    if isinstance(value, Decimal):
        s = canonical_decimal_str(value)
        return float(s) if "." in s else int(s)
    if isinstance(value, (list, tuple)):
        return [normalize_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [normalize_json_value(item) for item in value]
        return sorted(items, key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    if isinstance(value, dict):
        # Self-heal any legacy serialized `{"__type__": "decimal", "value": "..."}` dicts
        if set(value.keys()) == {"__type__", "value"} and value.get("__type__") == "decimal":
            s = canonical_decimal_str(value["value"])
            return float(s) if "." in s else int(s)
        out: dict[str, Any] = {}
        for k in sorted(value.keys()):
            if not isinstance(k, str):
                raise PayloadValidationError(f"Dictionary keys must be strings, got {type(k).__name__}")
            out[k] = normalize_json_value(value[k])
        return out
    raise PayloadValidationError(f"Unsupported value type in JSON payload: {type(value).__name__}")


def canonicalize_value(value: Any) -> Any:
    """Recursively convert Python values into deterministic JSON-serializable structures."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PayloadValidationError(f"Non-finite float cannot be canonically hashed: {value!r}")
        return {"__type__": "decimal", "value": canonical_decimal_str(value)}
    if isinstance(value, Decimal):
        return {"__type__": "decimal", "value": canonical_decimal_str(value)}
    if isinstance(value, (list, tuple)):
        return [canonicalize_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [canonicalize_value(item) for item in value]
        return sorted(items, key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k in sorted(value.keys()):
            if not isinstance(k, str):
                raise PayloadValidationError(f"Dictionary keys must be strings, got {type(k).__name__}")
            out[k] = canonicalize_value(value[k])
        return out
    raise PayloadValidationError(f"Unsupported value type in canonical payload: {type(value).__name__}")


def canonical_json(obj: Any) -> str:
    """Serialize any supported structure to deterministic compact UTF-8 JSON."""
    canon = canonicalize_value(obj)
    return json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(obj: Any) -> str:
    """Compute the deterministic lowercase SHA-256 hex digest of a canonical JSON structure."""
    data = canonical_json(obj).encode("utf-8")
    return hashlib.sha256(data).hexdigest()
