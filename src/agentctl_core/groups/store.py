"""The registry of groups, projects and layout on the hub: <state>/groups.json.

The file's `rev` counts its writes (JsonStore owns it); the revision of the registry is
`registry_rev`. Keys and entries that cannot be read are kept in the file as they are."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.agents import records
from agentctl_core.groups import rules
from agentctl_core.groups.ops import UNGROUPED, State, apply_op, follow
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Actor, Event
from agentctl_core.model import ids
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import (
    Agent,
    Assignment,
    Fleet,
    Group,
    LayoutEntry,
    Project,
    Registry,
)

FILE = "groups.json"
APPLIED_MAX = 500
FORGET_S = 14 * 24 * 3600.0
SECTIONS = {"groups": Group, "assign": Assignment, "projects": Project, "layout": LayoutEntry}


def journal(name: str, data: Mapping[str, Any], origin: str = "core") -> None:
    ctx = records.context()
    ctx.journal.append(Event(name, dict(data), None, iso(clock=ctx.clock), origin))


def _default() -> dict[str, Any]:
    empty: dict[str, Any] = {name: {} for name in (*SECTIONS, "gone", "seen")}
    revisions = {"registry_rev": 0, "projects_rev": 0, "layout_rev": 0}
    return {**empty, **revisions, "applied": [], "updated_at": ""}


def _file() -> JsonStore:
    ctx = records.context()
    return JsonStore(ctx.paths.state_dir / FILE, default=_default, clock=ctx.clock)


def _decode(data: Mapping[str, Any]) -> State:
    found: dict[str, dict[str, Any]] = {name: {} for name in SECTIONS}
    bad = []
    for name, cls in SECTIONS.items():
        for key, raw in data[name].items():
            try:
                found[name][key] = from_dict(cls, raw)
            except (ValueError, TypeError):
                bad.append(f"{name}/{key}")
    if bad:
        journal("group.bad_entry", {"entries": bad[:20], "count": len(bad)})
    registry = Registry(
        rev=data["registry_rev"],
        updated_at=data["updated_at"],
        groups=tuple(sorted(found["groups"].values(), key=lambda g: (g.order, g.name))),
        assign=found["assign"],
        projects=tuple(found["projects"].values()),
        projects_rev=data["projects_rev"],
        layout=found["layout"],
        layout_rev=data["layout_rev"],
        gone=dict(data["gone"]),
    )
    return State(registry, dict(data["gone"]))


def _sections(registry: Registry) -> dict[str, dict[str, Any]]:
    return {
        "groups": {g.id: g for g in registry.groups},
        "assign": dict(registry.assign),
        "projects": {p.id: p for p in registry.projects},
        "layout": dict(registry.layout),
    }


def _encode(data: dict[str, Any], before: State, after: State) -> dict[str, Any]:
    reg = after.registry
    old, new = _sections(before.registry), _sections(reg)
    out = dict(data)
    for name in SECTIONS:
        unread = {k: v for k, v in data[name].items() if k not in old[name]}
        kept = {k: {**data[name].get(k, {}), **to_dict(v)} for k, v in new[name].items()}
        out[name] = {**unread, **kept}
    return out | {
        "registry_rev": reg.rev,
        "projects_rev": reg.projects_rev,
        "layout_rev": reg.layout_rev,
        "updated_at": reg.updated_at,
        "gone": dict(after.gone),
    }


def load() -> State:
    return _decode(_default() | _file().read())


def view_local() -> Registry:
    return load().registry


LOOKUP_S = 3.0  # longest wait of one operation for other machines: the registry is locked, and
# the machine that sent the operation waits for the hub


def finder(known: Mapping[str, Mapping[str, Any]] | None = None) -> Callable[[str], Agent]:
    """Refs to records through the fleet. For a ref in `known` (what the machine that sent an
    operation knows of its agents) the record of this machine's cache is used when it has one, so
    that a machine the hub cannot ask can still have its agents grouped."""
    from agentctl_core.hosts import route

    until: list[float] = []  # set by the first lookup

    def find(ref: str) -> Agent:
        if known and ref in known:
            try:
                return route.resolve(ref, max_age=math.inf)
            except NotFound:
                host, key = ids.parse_ref(ref)
                data = known[ref]
                extra = {"git_common": data["git_common"]} if data.get("git_common") else {}
                return Agent(
                    key,
                    host or "",
                    "unknown",
                    cwd=data.get("cwd", ""),
                    parent=data.get("parent"),
                    extra=extra,
                )
        until[:] = until or [time.monotonic() + LOOKUP_S]
        try:
            return route.resolve(ref, wait=max(0.0, until[0] - time.monotonic()))
        except Refused as error:
            if error.code != "host_down":
                raise
            raise NotFound(str(error)) from None  # "host_down" here would mean the hub

    return find


def followed(state: State, op: str, args: Mapping[str, Any]) -> Mapping[str, Any]:
    """A move into a group that was merged since goes where that group went."""
    group = args.get("group")
    if op != "set" or not isinstance(group, str):
        return args
    target = follow(state.gone, group)
    if target is None:
        raise NotFound(f"group {group} was removed")
    return {**args, "group": target}


def apply_local(
    op: str,
    actor: Actor,
    expect_rev: int | None,
    args: Mapping[str, Any],
    *,
    at: str | None = None,
    idem: str | None = None,
    known: Mapping[str, Mapping[str, Any]] | None = None,
) -> Registry:
    now = at or iso(clock=records.context().clock)
    find = finder(known)
    result: dict[str, Any] = {}

    def change(read: dict[str, Any]) -> dict[str, Any] | None:
        data = _default() | read
        state = result["state"] = _decode(data)
        if idem is not None and idem in data["applied"]:
            return None
        wanted = result["args"] = followed(state, op, args)
        new = apply_op(
            state,
            op,
            wanted,
            now=now,
            actor=actor,
            find=find,
            expect_rev=expect_rev,
            rule_types=rules.types(),
        )
        if new is state:
            return None
        result["state"] = new
        result["changed"] = True
        out = _encode(data, state, new)
        if idem is not None:
            out["applied"] = [*data["applied"], idem][-APPLIED_MAX:]
        return out

    _file().update(change)
    registry = result["state"].registry
    if "changed" in result:
        _changed(op, registry, actor.surface)
    if op == "set" and at is not None and "args" in result:
        _conflicts(registry, result["args"], at)
    return registry


def _changed(op: str, reg: Registry, origin: str) -> None:
    revisions = {"rev": reg.rev, "projects_rev": reg.projects_rev, "layout_rev": reg.layout_rev}
    journal("group.changed", {"op": op, **revisions}, origin)


def _conflicts(reg: Registry, args: Mapping[str, Any], at: str) -> None:
    """A queued move lost to a move made after it."""
    group = args.get("group")
    lost = [
        ref
        for ref in args["ids"]
        if (now := reg.assign.get(ref)) and now.at > at and now.group != group
    ]
    if lost:
        journal("group.conflict", {"ids": lost, "at": at})


def gc(fleet: Fleet, *, now: float) -> bool:
    """Forget what dead agents leave behind. Nothing is decided about a host that did not
    answer."""
    answered = {row.name for row in fleet.hosts if row.up and not row.stale}
    cards = {card.ref: card for card in fleet.cards if card.host in answered}
    result: dict[str, Any] = {}

    def change(read: dict[str, Any]) -> dict[str, Any] | None:
        data = _default() | read
        state = _decode(data)
        new, seen = _collected(state, data["seen"], answered, cards, now)
        if new is not state:
            result["registry"] = new.registry
        elif seen == data["seen"]:
            return None
        return _encode(data, state, new) | {"seen": seen}

    _file().update(change)
    if "registry" not in result:
        return False
    _changed("gc", result["registry"], "core")
    return True


def _collected(
    state: State,
    before: Mapping[str, str],
    answered: set[str],
    cards: Mapping[str, Any],
    now: float,
) -> tuple[State, dict[str, str]]:
    reg, stamp = state.registry, iso(now)
    tracked = {*reg.assign, *(m for p in reg.projects for m in p.members)}
    seen = {ref: at for ref, at in before.items() if ref in tracked}
    seen |= {ref: stamp for ref in tracked if ref in cards}

    def absent(ref: str) -> bool:
        return ids.parse_ref(ref)[0] in answered and ref not in cards

    def forgotten(ref: str, at: str = "") -> bool:
        if not absent(ref):
            return False
        last = seen.get(ref) or at
        if not last:  # never seen and undated: start counting now
            seen[ref] = stamp
            return False
        return now - parse(last) > FORGET_S

    assign = {ref: a for ref, a in reg.assign.items() if not forgotten(ref, a.at)}
    projects, gone = _collected_projects(state, cards, absent, forgotten)
    live = {UNGROUPED, *(g.id for g in reg.groups if not g.archived), *(p.id for p in projects)}
    layout = {key: place for key, place in reg.layout.items() if key in live}
    moved = (assign != reg.assign, projects != reg.projects, layout != reg.layout)
    if not any(moved):
        return state, seen
    out = replace(
        reg,
        assign=assign,
        projects=projects,
        layout=layout,
        rev=reg.rev + moved[0],
        projects_rev=reg.projects_rev + moved[1],
        layout_rev=reg.layout_rev + moved[2],
        updated_at=stamp,
    )
    return State(out, gone), seen


def _collected_projects(
    state: State,
    cards: Mapping[str, Any],
    absent: Callable[[str], bool],
    forgotten: Callable[[str], bool],
) -> tuple[tuple[Project, ...], dict[str, str | None]]:
    groups: Iterable[Group] = state.registry.groups
    live = {UNGROUPED, *(g.id for g in groups if not g.archived)}
    kept, gone = [], dict(state.gone)
    for project in state.registry.projects:
        members = tuple(m for m in project.members if not forgotten(m))
        master = project.master
        if master and (absent(master) or (master in cards and cards[master].state == "dead")):
            master = None
        if project.group in live and members:
            master = master if master in members else None
            kept.append(replace(project, members=members, master=master))
        else:
            gone[project.id] = None
    return tuple(kept), gone
