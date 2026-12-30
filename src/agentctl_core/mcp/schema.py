"""The subset of JSON Schema that tool arguments are described and checked with."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

KEYWORDS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "enum",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
    "items",
    "description",
    "default",
}
TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}


def _is(value: Any, name: str) -> bool:
    if isinstance(value, bool) and name in ("integer", "number"):
        return False
    return isinstance(value, TYPES[name])


def _names(kind: Any) -> list[str]:
    return [kind] if isinstance(kind, str) else list(kind)


def _size(schema: Mapping[str, Any], size: float, low: str, high: str, unit: str) -> str | None:
    if low in schema and size < schema[low]:
        return f"must be at least {schema[low]}{unit}"
    if high in schema and size > schema[high]:
        return f"must be at most {schema[high]}{unit}"
    return None


def check(schema: Mapping[str, Any], value: Any, path: str = "arguments") -> str | None:
    """None when `value` fits `schema`, else one message."""
    names = _names(schema.get("type", []))
    if names and not any(_is(value, name) for name in names):
        return f"{path}: must be {' or '.join(names)}"
    if "enum" in schema and value not in schema["enum"]:
        return (
            f"{path}: must be one of {', '.join(str(v) for v in schema['enum'] if v is not None)}"
        )
    problem = None
    if isinstance(value, str):
        problem = _size(schema, len(value), "minLength", "maxLength", " characters")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        problem = _size(schema, value, "minimum", "maximum", "")
    elif isinstance(value, list):
        problem = _size(schema, len(value), "minItems", "maxItems", " items")
        if problem is None and "items" in schema:
            found = (check(schema["items"], v, f"{path}[{i}]") for i, v in enumerate(value))
            return next(filter(None, found), None)
    elif isinstance(value, dict):
        return _object(schema, value, path)
    return f"{path}: {problem}" if problem else None


def _object(schema: Mapping[str, Any], value: dict[str, Any], path: str) -> str | None:
    for name in schema.get("required", ()):
        if name not in value:
            return f"{path}.{name}: is required"
    properties = schema.get("properties", {})
    for name, item in value.items():
        if name in properties:
            problem = check(properties[name], item, f"{path}.{name}")
            if problem:
                return problem
        elif schema.get("additionalProperties") is False:
            return f"{path}.{name}: is not an argument"
    return None


def validate_schema(schema: Mapping[str, Any]) -> None:
    """ValueError when `schema` uses anything `check` would not enforce."""
    if not isinstance(schema, Mapping):
        raise ValueError("a schema must be an object")
    unknown = sorted(set(schema) - KEYWORDS)
    if unknown:
        raise ValueError(f"unknown schema keywords: {', '.join(unknown)}")
    if any(name not in TYPES for name in _names(schema.get("type", []))):
        raise ValueError(f"unknown type: {schema['type']!r}")
    if schema.get("additionalProperties", False) is not False:
        raise ValueError("additionalProperties may only be false")
    for inner in schema.get("properties", {}).values():
        validate_schema(inner)
    if "items" in schema:
        validate_schema(schema["items"])
