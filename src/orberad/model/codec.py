"""JSON form of the declared dataclasses: field names are the keys, both ways."""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Mapping
from functools import cache
from typing import Any, TypeVar, Union

T = TypeVar("T")

_SCALARS: dict[type, str] = {
    str: "a string",
    int: "an integer",
    float: "a number",
    bool: "a boolean",
}


@dataclasses.dataclass(frozen=True)
class _Schema:
    fields: tuple[tuple[str, Any, bool], ...]  # (name, type hint, has a default)
    flatten: str | None  # the field that collects unknown keys
    declared: frozenset[str]  # names written as keys of their own


@cache
def _schema(cls: type) -> _Schema:
    hints = typing.get_type_hints(cls)
    fields, flatten = [], None
    for f in dataclasses.fields(cls):
        if f.metadata.get("flatten"):
            flatten = f.name
            continue
        has_default = (
            f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING
        )
        fields.append((f.name, hints[f.name], has_default))
    return _Schema(tuple(fields), flatten, frozenset(name for name, _, _ in fields))


def to_dict(obj: Any) -> Any:
    """Plain JSON-able data: dataclasses become dicts, tuples become lists."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        schema = _schema(type(obj))
        out = {name: to_dict(getattr(obj, name)) for name, _, _ in schema.fields}
        if schema.flatten is not None:
            for key, value in getattr(obj, schema.flatten).items():
                if key not in schema.declared:
                    out[key] = to_dict(value)
        return out
    if isinstance(obj, Mapping):
        return {key: to_dict(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_dict(value) for value in obj]
    return obj


def from_dict(cls: type[T], data: Mapping[str, Any]) -> T:
    """Build `cls` from its JSON form; ValueError("Class.field: reason") if it does not fit."""
    return _object(cls, data, cls.__name__)


def _object(cls: type[T], data: Any, path: str) -> T:
    if not isinstance(data, Mapping):
        raise ValueError(f"{path}: expected an object")
    schema = _schema(cls)
    values: dict[str, Any] = {}
    for name, hint, has_default in schema.fields:
        if name in data:
            values[name] = _value(hint, data[name], f"{path}.{name}")
        elif not has_default:
            raise ValueError(f"{path}.{name}: missing")
    if schema.flatten is not None:
        values[schema.flatten] = {k: v for k, v in data.items() if k not in schema.declared}
    return cls(**values)


def _value(hint: Any, value: Any, path: str) -> Any:
    if hint is Any:
        return value
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (Union, types.UnionType):
        inner = [a for a in args if a is not type(None)]
        if len(inner) != 1 or len(args) != 2:
            raise TypeError(f"{path}: unsupported type {hint}")
        return None if value is None else _value(inner[0], value, path)
    if value is None:
        raise ValueError(f"{path}: must not be null")
    if hint in _SCALARS:
        return _scalar(hint, value, path)
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return _object(hint, value, path)
    if origin in (tuple, list):
        return _sequence(origin, args, value, path)
    if origin in (dict, Mapping) and args[0] is str:
        if not isinstance(value, Mapping):
            raise ValueError(f"{path}: expected an object")
        for key in value:
            if not isinstance(key, str):
                raise ValueError(f"{path}: keys must be strings")
        return {k: _value(args[1], v, f"{path}.{k}") for k, v in value.items()}
    raise TypeError(f"{path}: unsupported type {hint}")


def _scalar(hint: type, value: Any, path: str) -> Any:
    # bool is a subclass of int, but a flag is never a number here.
    accepted = (int, float) if hint is float else hint
    if not isinstance(value, accepted) or (hint is not bool and isinstance(value, bool)):
        raise ValueError(f"{path}: expected {_SCALARS[hint]}")
    if hint is float:
        try:
            return float(value)
        except OverflowError:
            raise ValueError(f"{path}: number too large") from None
    return value


def _sequence(origin: type, args: tuple[Any, ...], value: Any, path: str) -> Any:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{path}: expected a list")
    if origin is list or (len(args) == 2 and args[1] is Ellipsis):
        item_types: tuple[Any, ...] = (args[0],) * len(value)
    elif len(value) == len(args):
        item_types = args  # a fixed-length tuple such as tuple[int, int]
    else:
        raise ValueError(f"{path}: expected {len(args)} items")
    pairs = zip(item_types, value, strict=True)
    return origin(_value(t, v, f"{path}[{i}]") for i, (t, v) in enumerate(pairs))
