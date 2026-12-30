"""Named objects with a version that one contributor offers to the others."""

from __future__ import annotations

import operator
import re
from typing import Any

from agentctl_core.kernel.errors import FrozenError, PointError, ServiceMissing

_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?\Z")
_CLAUSE = re.compile(r"(>=|<=|==|>|<)\s*([\d.]+)\Z")
_COMPARE = {
    ">=": operator.ge,
    "<=": operator.le,
    "==": operator.eq,
    ">": operator.gt,
    "<": operator.lt,
}


def _parse(version: str) -> tuple[int, int, int]:
    found = _VERSION.match(version)
    if not found:
        raise ValueError(f"not a MAJOR.MINOR[.PATCH] version: {version!r}")
    return int(found[1]), int(found[2]), int(found[3] or 0)


def _fits(version: str, spec: str) -> bool:
    """Whether a version satisfies a spec such as ">=1.2,<2.0"; "" is any."""
    have = _parse(version)
    fits = True
    for clause in filter(None, (part.strip() for part in spec.split(","))):
        found = _CLAUSE.match(clause)
        if not found:
            raise ValueError(f"not a version spec: {spec!r}")
        wanted = found[2] if "." in found[2] else f"{found[2]}.0"  # "<2" means "<2.0"
        fits = _COMPARE[found[1]](have, _parse(wanted)) and fits
    return fits


class Services:
    def __init__(self) -> None:
        self._services: dict[str, tuple[Any, str, str]] = {}  # name -> (object, version, owner)
        self.frozen = False

    def provide(self, name: str, obj: Any, *, version: str, owner: str) -> None:
        if self.frozen:
            raise FrozenError("services are frozen")
        _parse(version)
        if name in self._services:
            first = self._services[name][2]
            raise PointError(f"service {name} provided twice, by {first} and {owner}")
        self._services[name] = (obj, version, owner)

    def require(self, name: str, spec: str = "") -> Any:
        if name not in self._services:
            raise ServiceMissing(f"no service {name}")
        obj, version, _ = self._services[name]
        if not _fits(version, spec):
            raise ServiceMissing(f"service {name} is version {version}, needed {spec}")
        return obj

    def get(self, name: str, spec: str = "") -> Any | None:
        try:
            return self.require(name, spec)
        except ServiceMissing:
            return None

    def version(self, name: str) -> str | None:
        found = self._services.get(name)
        return None if found is None else found[1]

    def freeze(self) -> None:
        self.frozen = True
