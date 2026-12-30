"""Every group operation as a pure function: a state and an operation in, a new state out.

The store on the hub, the prediction of a queued move and the fixture backend all run this code, so
they refuse the same things and move the same revisions. Nothing here reads or writes anything."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from agentctl_core.groups.args import (
    RULE_TYPES,
    bad,
    colour_of,
    description_of,
    flag,
    id_list,
    keywords_of,
    name_of,
    place_of,
    remembered,
    rule_of,
    same_rule,
    take,
)
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import (
    Actor,
    Agent,
    Assignment,
    Group,
    LayoutEntry,
    Project,
    Registry,
)

UNGROUPED = "__none"
# op -> (required arguments, optional ones). "project" checks its own, by action.
OPS = {
    "new": ("name", "colour rules description source"),
    "set": ("ids", "group auto remember source why"),
    "rename": ("group new_name", "colour"),
    "merge": ("from_group into", ""),
    "rm": ("group", "yes"),
    "rule": ("group action rule", ""),
    "order": ("group n", ""),
    "reorder": ("ids", ""),
    "describe": ("group", "description keywords"),
    "layout": ("", "layouts reset"),
    "project": None,
}
# The revision an operation checks `expect_rev` against; every other one uses the groups'.
REVISIONS = {"layout": "layout_rev", "project": "projects_rev"}
PALETTE = (39, 141, 208, 114, 203, 80, 179, 147, 110, 176)
IDS_MAX, RULES_MAX, KEYWORDS_MAX, LAYOUT_MAX = 200, 50, 20, 300
COORD_MAX, RADIUS = 100_000, (40, 2000)
# What `set` may store; all but "manual" are the program's own doing, never a surface's.
SOURCES = ("manual", "inherit", "auto")
WHY_MAX = 120


@dataclass(frozen=True)
class State:
    registry: Registry
    # removed group or project id -> the group it was merged into, or None
    gone: Mapping[str, str | None] = field(default_factory=dict)


@dataclass
class Work:
    """The working copy one operation changes; dropped when the operation is refused."""

    groups: dict[str, Group]
    assign: dict[str, Assignment]
    projects: dict[str, Project]
    layout: dict[str, LayoutEntry]
    gone: dict[str, str | None]


@dataclass(frozen=True)
class _Call:
    now: str
    actor: Actor
    find: Callable[[str], Agent]
    rule_types: Collection[str]


def empty(now: str = "") -> State:
    return State(Registry(updated_at=now))


def apply_op(
    state: State,
    op: str,
    args: Mapping[str, Any],
    *,
    now: str,
    actor: Actor,
    find: Callable[[str], Agent],
    expect_rev: int | None = None,
    rule_types: Collection[str] = RULE_TYPES,
) -> State:
    """The state after `op`; `state` itself when nothing changes."""
    if actor.role != "owner":
        raise Refused("viewer", "a viewer can only look")
    if op not in OPS:
        raise bad(f"unknown group operation {op!r}")
    if OPS[op]:
        take(args, f"group {op}", *OPS[op])
    given = {"source", "why"} & set(args)
    if given and actor.surface != "core" and not _plugin_auto(op, actor, args):
        raise bad(f"group {op} does not take {', '.join(sorted(given))}")
    old = state.registry
    current = getattr(old, REVISIONS.get(op, "rev"))
    if expect_rev is not None and expect_rev != current:
        raise Conflict(current)
    work = Work(
        {g.id: g for g in old.groups},
        dict(old.assign),
        {p.id: p for p in old.projects},
        dict(old.layout),
        dict(state.gone),
    )
    if op == "project":
        from agentctl_core.groups.projects import apply_project  # it imports this module

        apply_project(work, args, now=now, actor=actor, find=find)
    else:
        _OPERATIONS[op](work, args, _Call(now, actor, find, rule_types))
    return _commit(state, work, op, now)


def _commit(state: State, work: Work, op: str, now: str) -> State:
    old = state.registry
    grouping = work.groups != {g.id: g for g in old.groups} or work.assign != old.assign
    projects = work.projects != {p.id: p for p in old.projects}
    layout = work.layout != old.layout
    if not (grouping or projects or layout):
        return state
    registry = replace(
        old,
        rev=old.rev + grouping,
        updated_at=now,
        groups=tuple(sorted(work.groups.values(), key=lambda g: (g.order, g.name))),
        assign=work.assign,
        projects=tuple(work.projects.values()),
        projects_rev=old.projects_rev + projects,
        layout=work.layout,
        # a removed circle takes its place along without a new layout
        layout_rev=old.layout_rev + (op == "layout" and layout),
        gone=dict(work.gone),
    )
    return State(registry, work.gone)


def follow(gone: Mapping[str, str | None], gid: str) -> str | None:
    """Where a removed group went; `gid` itself when it lives, None when it was removed."""
    found: str | None = gid
    for _ in range(10):
        if found not in gone:
            return found
        found = gone[found]
    return None


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_.-]+", "-", name.lower()).strip("-.")[:60] or "group"


def free_id(prefix: str, name: str, taken: set[str]) -> str:
    base = f"{prefix}-{slug(name)}"
    found, number = base, 2
    while found in taken:
        found, number = f"{base}-{number}", number + 1
    return found


def records_of(find: Callable[[str], Agent], value: Any, name: str, limit: int) -> dict[str, Agent]:
    """The agents a list of refs names, by their full ref, in the order given."""
    found = [find(ref) for ref in id_list(value, name, limit)]
    return {ids.ref(rec.host, rec.key): rec for rec in found}


def group_of(work: Work, gid: Any) -> Group:
    group = work.groups.get(gid) if isinstance(gid, str) else None
    if group is None:
        raise NotFound(f"no group {gid!r}")
    return group


def drop_project(work: Work, pid: str) -> None:
    del work.projects[pid]
    work.gone[pid] = None
    work.layout.pop(pid, None)


def _drop_group(work: Work, gid: str, into: str | None) -> None:
    del work.groups[gid]
    work.gone[gid] = into
    work.layout.pop(gid, None)


def _put(work: Work, group: Group, **fields: Any) -> None:
    work.groups[group.id] = replace(group, **fields)


def _free_name(work: Work, value: Any, keep: str | None = None) -> str:
    name = name_of(value, "a group name")
    if any(g.id != keep and g.name.lower() == name.lower() for g in work.groups.values()):
        raise bad(f"group {name} already exists")
    return name


def _new(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    name = _free_name(work, args["name"])
    rules = args.get("rules") or []
    if not isinstance(rules, (list, tuple)) or len(rules) > RULES_MAX:
        raise bad(f"rules must be a list of at most {RULES_MAX}")
    source = args.get("source", "manual")
    if source not in ("manual", "auto"):
        raise bad("the source of a new group is manual or auto")
    # A group made automatically must not bring back one that somebody removed.
    if source == "auto" and f"g-{slug(name)}" in work.gone:
        raise bad(f"group {name} was removed")
    used = {g.colour for g in work.groups.values()}
    colour = args.get("colour")
    if colour is None:
        colour = next((c for c in PALETTE if c not in used), PALETTE[len(used) % len(PALETTE)])
    gid = free_id("g", name, set(work.groups) | set(work.gone))
    work.groups[gid] = Group(
        gid,
        name,
        colour_of(colour),
        max((g.order for g in work.groups.values()), default=0) + 1,
        source=source,
        created=call.now,
        description=description_of(args.get("description")),
        rules=tuple(rule_of(r, call.rule_types) for r in rules),
    )


def _set(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    auto, remember = flag(args, "auto"), flag(args, "remember")
    if auto and call.actor.surface == "core":  # deleted agents: there is no record to look up
        found = dict.fromkeys(id_list(args["ids"], "ids", IDS_MAX))
    else:
        found = records_of(call.find, args["ids"], "ids", IDS_MAX)
    gid = args.get("group")
    if auto and (gid is not None or remember):
        raise bad("auto takes no group and nothing to remember")
    if not auto and gid is None:
        raise bad("group set needs a group, or auto")
    group = None if auto else group_of(work, gid)
    source, why = args.get("source", "manual"), args.get("why", "set by hand")
    if source not in SOURCES:
        raise bad(f"a source is one of {', '.join(SOURCES)}")
    if not isinstance(why, str) or len(why) > WHY_MAX:
        raise bad(f"why must be a text of at most {WHY_MAX} characters")
    by = call.actor.agent or call.actor.surface
    plugin = call.actor.surface.startswith("plugin:")
    moved = []
    for ref, rec in found.items():
        old = work.assign.get(ref)
        # A move by hand that is newer than this one stands: a queued move arrives late; a
        # plugin's guess never replaces one.
        if old is not None and old.source == "manual" and (old.at > call.now or plugin):
            continue
        moved.append(rec)
        if group is None:
            work.assign.pop(ref, None)
        # A store that keeps no times (the fixture) has nothing to renew.
        elif old is None or old.at or (old.group, old.source) != (group.id, source):
            work.assign[ref] = Assignment(group.id, source, why, call.now, by)
    if remember and group is not None:
        _remember(work, group, moved)


def _plugin_auto(op: str, actor: Actor, args: Mapping[str, Any]) -> bool:
    """A plugin may say that its own guess placed agents: `set` with `source="auto"` only."""
    return op == "set" and actor.surface.startswith("plugin:") and args.get("source") == "auto"


def _remember(work: Work, group: Group, records: list[Agent]) -> None:
    _put(work, group, rules=remembered(group.rules, records)[:RULES_MAX])


def _rename(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    group = group_of(work, args["group"])
    name, colour = _free_name(work, args["new_name"], keep=group.id), args.get("colour")
    _put(work, group, name=name, colour=group.colour if colour is None else colour_of(colour))


def _merge(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    source, target = group_of(work, args["from_group"]), group_of(work, args["into"])
    if source.id == target.id:
        raise bad("cannot merge a group into itself")
    work.assign = {
        ref: replace(a, group=target.id) if a.group == source.id else a
        for ref, a in work.assign.items()
    }
    rules = list(target.rules)
    rules += [r for r in source.rules if not any(same_rule(r, x) for x in rules)]
    _put(work, target, rules=tuple(rules))
    work.projects = {
        pid: replace(p, group=target.id) if p.group == source.id else p
        for pid, p in work.projects.items()
    }
    _drop_group(work, source.id, target.id)


def _rm(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    group = group_of(work, args["group"])
    members = sum(a.group == group.id for a in work.assign.values())
    if members and not flag(args, "yes"):
        raise Refused("confirm_required", f"group {group.name} holds {members} agent(s)")
    work.assign = {ref: a for ref, a in work.assign.items() if a.group != group.id}
    for pid in [p.id for p in work.projects.values() if p.group == group.id]:
        drop_project(work, pid)
    _drop_group(work, group.id, None)


def _rule(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    group, rule = group_of(work, args["group"]), rule_of(args["rule"], call.rule_types)
    found = any(same_rule(rule, r) for r in group.rules)
    if args["action"] == "add":
        if found:
            return
        if len(group.rules) >= RULES_MAX:
            raise bad(f"a group holds at most {RULES_MAX} rules")
        _put(work, group, rules=(*group.rules, rule))
    elif args["action"] == "rm":
        if not found:
            raise NotFound(f"no such rule on {group.name}")
        _put(work, group, rules=tuple(r for r in group.rules if not same_rule(rule, r)))
    else:
        raise bad("a rule action is add or rm")


def _order(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    group, n = group_of(work, args["group"]), args["n"]
    if not isinstance(n, int) or isinstance(n, bool) or abs(n) > 1_000_000:
        raise bad("n must be a whole number")
    _put(work, group, order=n)


def _reorder(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    first = [group_of(work, g).id for g in id_list(args["ids"], "ids", IDS_MAX)]
    ordered = sorted(work.groups.values(), key=lambda g: (g.order, g.name))
    rest = [g.id for g in ordered if g.id not in first]
    for number, gid in enumerate(first + rest, 1):
        _put(work, work.groups[gid], order=number)


def _describe(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    group = group_of(work, args["group"])
    if "description" not in args and "keywords" not in args:
        raise bad("group describe needs a description or keywords")
    fields: dict[str, Any] = {}
    if "description" in args:
        fields["description"] = description_of(args["description"])
    if "keywords" in args:
        fields["keywords"] = keywords_of(args["keywords"], KEYWORDS_MAX)
    _put(work, group, **fields)


def _layout(work: Work, args: Mapping[str, Any], call: _Call) -> None:
    patch = args.get("layouts")
    patch = {} if patch is None else patch
    if not isinstance(patch, Mapping) or len(patch) > LAYOUT_MAX:
        raise bad(f"layouts must be an object of at most {LAYOUT_MAX} entries")
    if flag(args, "reset"):
        if patch:
            raise bad("a reset takes no layouts")
        work.layout = {}
        return
    known = {UNGROUPED, *work.groups, *work.projects}
    by = call.actor.agent or call.actor.surface
    for key, place in patch.items():
        if place is None:
            work.layout.pop(key, None)
            continue
        x, y, r = place_of(place, COORD_MAX, RADIUS)
        old = work.layout.get(key)
        # An unknown key is a drag that lost a race with a removal: skipped.
        if key in known and (old is None or (old.x, old.y, old.r) != (x, y, r)):
            work.layout[key] = LayoutEntry(x, y, r, call.now, by)


_OPERATIONS: dict[str, Callable[[Work, Mapping[str, Any], _Call], None]] = {
    f.__name__[1:]: f
    for f in (_new, _set, _rename, _merge, _rm, _rule, _order, _reorder, _describe, _layout)
}
