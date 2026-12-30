"""Turn a list of contributors into a frozen registry of points and services.

register() only records; the records are applied in passes (define, provide, contribute), so
the order of a plugin and its extender does not matter. A failing plugin is left out, with
everything that requires it, and the passes run again.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.api import Api, State
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import BootEntry, Contributor
from agentctl_core.kernel.errors import BootError, PointError
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.points import Points
from agentctl_core.kernel.services import Services

_PASSES = ("define", "provide", "contribute")
_TWIN = "duplicate id"
_DISABLED = "disabled in config"


def _log() -> logging.Logger:
    return log.get("boot")  # not at import: the level comes from the environment


@dataclass
class Booted:
    points: Points
    services: Services
    bus: Bus
    config: Config
    paths: Paths
    clock: Clock
    report: tuple[BootEntry, ...]


@dataclass
class _Node:
    index: int
    contributor: Any
    id: str
    owner: str
    requires: tuple[str, ...]
    optional: tuple[str, ...]
    status: str = "ok"
    reason: str = ""
    api: Api | None = field(default=None, repr=False)

    def drop(self, status: str, reason: str) -> None:
        if status == "failed" and self.owner == "core":
            raise BootError(f"core contributor {self.id} failed: {reason}")
        self.status, self.reason = status, reason
        _log().warning("contributor %s %s: %s", self.id, status, reason)


def boot(
    contributors: Sequence[Contributor],
    *,
    paths: Paths,
    config: Config,
    bus: Bus | None = None,
    clock: Clock | None = None,
    surface: str = "core",
    disabled: Collection[str] = (),
) -> Booted:
    """Contributors whose owner is in `disabled` are skipped, with everything that requires them."""
    if "core" in disabled:
        raise BootError("core cannot be disabled")
    bus = bus or Bus()
    clock = clock or SystemClock()
    nodes = [_node(i, c) for i, c in enumerate(contributors)]
    state = State()
    state.surface = surface
    state.audit = _given(contributors, "audit_writer")
    state.persons = _given(contributors, "persons_provider")
    order = _order(nodes, disabled)
    for node in order:
        _cascade(nodes)
        if node.status != "ok":
            continue
        node.api = Api(
            owner=node.owner,
            contributor=node.id,
            paths=paths,
            config=config,
            bus=bus,
            clock=clock,
            state=state,
        )
        try:
            node.contributor.register(node.api)
        except (Exception, SystemExit) as error:
            node.drop("failed", _describe(error))
    applied = None
    while applied is None:
        _cascade(nodes)
        applied = _apply([n for n in order if n.status == "ok"])
    points, services = applied
    points.freeze()
    services.freeze()
    booted = Booted(points, services, bus, config, paths, clock, ())
    state.booted = booted
    booted.report = _report(nodes)
    _ready(order, booted)
    booted.report = _report(nodes)  # an on_ready callback may have failed
    _log().debug("booted for %s: %d contributors", surface, len(nodes))
    return booted


def _given(contributors: Sequence[Contributor], name: str) -> Any:
    """What a contributor of core gives the recorders, or None."""
    found = (c for c in contributors if c.owner == "core" and hasattr(c, name))
    return next((getattr(c, name) for c in found), None)


def _report(nodes: list[_Node]) -> tuple[BootEntry, ...]:
    return tuple(BootEntry(n.id, n.owner, n.status, n.reason) for n in nodes)


def _node(index: int, contributor: Any) -> _Node:
    return _Node(
        index,
        contributor,
        contributor.id,
        contributor.owner,
        tuple(getattr(contributor, "requires", ())),
        tuple(getattr(contributor, "optional", ())),
    )


def _describe(error: BaseException) -> str:
    return str(error) or type(error).__name__


def _cascade(nodes: list[_Node]) -> None:
    """Skip everything that requires an owner with a skipped or failed contributor."""
    changed = True
    while changed:
        changed = False
        broken = {n.owner: _how(n) for n in nodes if n.status != "ok" and n.reason != _TWIN}
        for node in nodes:
            if node.status != "ok":
                continue
            for owner in node.requires:
                if owner != node.owner and owner in broken:
                    node.drop("skipped", f"requires {owner}, which {broken[owner]}")
                    changed = True
                    break


def _how(node: _Node) -> str:
    """Why a dependant cannot use this contributor's owner."""
    if node.reason == _DISABLED:
        return "is disabled"
    return "failed" if node.status == "failed" else "was skipped"


def _order(nodes: list[_Node], disabled: Collection[str]) -> list[_Node]:
    """Check ids, disabled owners, requirements and cycles; order the rest, ties in list order."""
    seen: set[str] = set()
    for node in nodes:
        if node.id in seen:
            node.drop("failed", _TWIN)
        seen.add(node.id)
    for node in nodes:
        if node.status == "ok" and node.owner in disabled:
            node.drop("skipped", _DISABLED)
    present = {n.owner for n in nodes} | {"core"}
    for node in nodes:
        missing = [o for o in node.requires if o not in present]
        if node.status == "ok" and missing:
            node.drop("skipped", f"requires {missing[0]}, which is not installed")
    _cascade(nodes)

    live = [n for n in nodes if n.status == "ok"]
    after = {
        n.index: [
            d.index for d in live if d.owner != n.owner and d.owner in (*n.requires, *n.optional)
        ]
        for n in live
    }
    for node in [n for n in live if _reaches_itself(n.index, after)]:
        node.drop("skipped", "part of a dependency cycle")
    _cascade(nodes)

    waiting = [n for n in nodes if n.status == "ok"]
    order: list[_Node] = []
    while waiting:
        left = {n.index for n in waiting}
        node = next(n for n in waiting if not left.intersection(after[n.index]))
        waiting.remove(node)
        order.append(node)
    return order


def _reaches_itself(start: int, after: dict[int, list[int]]) -> bool:
    todo, seen = list(after[start]), set()
    while todo:
        index = todo.pop()
        if index == start:
            return True
        if index not in seen:
            seen.add(index)
            todo += after[index]
    return False


def _apply(nodes: list[_Node]) -> tuple[Points, Services] | None:
    """One run of the passes over fresh registries; None when a contributor failed."""
    points, services = Points(), Services()
    for wanted in _PASSES:
        for node in nodes:
            assert node.api is not None
            try:
                for op, args, kwargs in node.api.calls:
                    if op == wanted:
                        _one(node, (op, args, kwargs), points, services)
            except (Exception, SystemExit) as error:
                node.drop("failed", _describe(error))
                return None
    return points, services


def _one(node: _Node, call: tuple[str, tuple, dict], points: Points, services: Services) -> None:
    op, args, kwargs = call
    if op == "define":
        points.define(*args, owner=node.owner, **kwargs)
    elif op == "provide":
        services.provide(*args, owner=node.owner, **kwargs)
    else:
        name, item = args
        if name in points.defined():
            points.contribute(name, item, owner=node.owner)
            return
        target = name.partition(".")[0]
        if target == "core" or target in node.requires or target not in node.optional:
            raise PointError(f"no extension point {name}")
        _log().info("%s: %s is not defined, contribution ignored", node.id, name)


def _ready(order: list[_Node], booted: Booted) -> None:
    live = [n for n in order if n.status == "ok"]
    for node in live:
        assert node.api is not None
        node.api.bus.activate()
    for node in live:
        assert node.api is not None
        for callback in node.api.ready:
            try:
                callback(booted)
            except (Exception, SystemExit) as error:
                node.drop("failed", f"on_ready: {_describe(error)}")
                break
