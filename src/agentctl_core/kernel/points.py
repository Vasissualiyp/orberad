"""Extension points: named lists that contributors define and add items to, then frozen."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from agentctl_core.kernel.errors import FrozenError, PointError

_OWNER = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")


@dataclass
class _Point:
    name: str
    item_type: type | None
    owner: str
    key: str | tuple[str, ...] | None
    validate: Callable[[Any, str], None] | None
    doc: str
    items: list[Any] = field(default_factory=list)
    keys: dict[str, tuple[Any, str]] = field(default_factory=dict)  # key -> (item, owner)

    def key_of(self, item: Any) -> str:
        names = (self.key,) if isinstance(self.key, str) else self.key or ()
        parts = []
        for name in names:
            value = item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)
            if value is None:
                raise PointError(f"{self.name}: an item has no {name}")
            parts.append(str(value))
        return " ".join(parts)


class Points:
    def __init__(self) -> None:
        self._points: dict[str, _Point] = {}
        self.frozen = False

    def _open(self) -> None:
        if self.frozen:
            raise FrozenError("extension points are frozen")

    def _point(self, name: str) -> _Point:
        try:
            return self._points[name]
        except KeyError:
            raise PointError(f"no extension point {name}") from None

    def define(
        self,
        name: str,
        item_type: type | None,
        *,
        owner: str,
        key: str | tuple[str, ...] | None = None,
        validate: Callable[[Any, str], None] | None = None,
        doc: str = "",
    ) -> None:
        self._open()
        prefix = f"{owner}."
        if not _OWNER.match(owner) or not name.startswith(prefix) or name == prefix:
            raise PointError(f"{owner} may only define points named {owner}.<name>, not {name}")
        if name in self._points:
            first = self._points[name].owner
            raise PointError(f"point {name} defined twice, by {first} and {owner}")
        self._points[name] = _Point(name, item_type, owner, key, validate, doc)

    def contribute(self, name: str, item: Any, *, owner: str) -> None:
        self._open()
        point = self._point(name)
        if isinstance(point.item_type, type) and not isinstance(item, point.item_type):
            wanted = point.item_type.__name__
            raise PointError(f"{name}: {owner} contributed {type(item).__name__}, not {wanted}")
        key = None if point.key is None else point.key_of(item)
        if point.validate is not None:
            point.validate(item, owner)
        if key is not None:
            if key in point.keys:
                first = point.keys[key][1]
                raise PointError(f"{name}: {key!r} contributed twice, by {first} and {owner}")
            point.keys[key] = (item, owner)
        point.items.append(item)

    def items(self, name: str) -> tuple[Any, ...]:
        return tuple(self._point(name).items)

    def get(self, name: str, key: str) -> Any | None:
        found = self._point(name).keys.get(key)
        return None if found is None else found[0]

    def owner_of(self, name: str, key: str) -> str | None:
        found = self._point(name).keys.get(key)
        return None if found is None else found[1]

    def defined(self) -> tuple[str, ...]:
        return tuple(self._points)

    def freeze(self) -> None:
        self.frozen = True
