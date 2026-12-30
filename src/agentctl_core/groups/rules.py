"""Which group an agent is in: by hand, by the groups' rules, by who started it, or by the
agents beside it. Nothing here is stored."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.agents import records as context_of
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.contrib import GroupRule
from agentctl_core.kernel.types import Event
from agentctl_core.model import ids
from agentctl_core.model.types import Agent, Assignment, Fleet, Group, GroupRow, Registry

BUILTIN = ("git_common", "cwd_prefix", "project")
HOME = re.compile(r"^(/home/[^/]+|/Users/[^/]+|/root)(?=/|$)")
SIBLING_MIN = 1
PARENTS_MAX = 5

_plugins: dict[str, GroupRule] = {}
_failed: set[str] = set()  # plugin rule types whose error has been journaled


def install(items: Iterable[GroupRule]) -> None:
    _plugins.clear()
    _plugins.update({item.type: item for item in items if item.type not in BUILTIN})


def types() -> tuple[str, ...]:
    return (*BUILTIN, *_plugins)


def _under(cwd: str, value: str) -> bool:
    """Whether cwd is `value` or lies under it; `~` is the home of the machine of the cwd."""
    cwd, top = cwd.rstrip("/"), value.rstrip("/")
    if top.startswith("~"):
        cwd = HOME.sub("~", cwd)
    return cwd == top or cwd.startswith(top + "/")


def _git(path: str) -> str:
    path = path.rstrip("/")
    return path if path.endswith("/.git") else f"{path}/.git"


def git_common(rec: Agent) -> str:
    value = rec.extra.get("git_common")
    return value if isinstance(value, str) else ""


def matches(rule: Mapping[str, Any], rec: Agent) -> bool:
    kind, value = rule.get("type"), rule.get("value")
    host = str(rule.get("host") or "*")
    if not isinstance(value, str) or (host != "*" and host.lower() != rec.host.lower()):
        return False
    if kind == "cwd_prefix":
        return bool(rec.cwd) and _under(rec.cwd, value)
    if kind == "git_common":
        common = git_common(rec)
        if not common:
            return bool(rec.cwd) and _under(rec.cwd, _git(value).removesuffix("/.git"))
        if value.startswith("~"):
            common = HOME.sub("~", common)
        return _git(common) == _git(value)
    if kind == "project":
        return bool(rec.project) and value.casefold() in _aliases(rec.project)
    return _plugin_matches(str(kind), rule, rec)


def _aliases(project: str) -> set[str]:
    """The name and, for a project of config `[[projects]]` so named, its aliases."""
    found = {project.casefold()}
    entries = context_of.context().config.get("projects", [])
    for entry in entries if isinstance(entries, list) else []:
        named = isinstance(entry, dict) and str(entry.get("name")).casefold() in found
        if named and isinstance(entry.get("aliases"), list):
            found |= {a.casefold() for a in entry["aliases"][:10] if isinstance(a, str)}
    return found


def _plugin_matches(kind: str, rule: Mapping[str, Any], rec: Agent) -> bool:
    if kind not in _plugins:
        return False
    try:
        return bool(_plugins[kind].match(rec, dict(rule)))
    except Exception as error:  # a plugin's fault must not take the fleet down
        if kind not in _failed:
            _failed.add(kind)
            ctx = context_of.context()
            data = {"type": kind, "error": str(error)}
            ctx.journal.append(Event("group.rule_error", data, None, iso(clock=ctx.clock), "core"))
        return False


def shared_by_all(path: str) -> bool:
    """A home, /tmp or / says nothing about what two agents are doing."""
    path = path.rstrip("/")
    return path in ("", "/tmp") or HOME.sub("~", path) == "~"  # noqa: S108 - no file


def _places(rec: Agent) -> list[tuple[str, ...]]:
    found: list[tuple[str, ...]] = []
    common = git_common(rec)
    if common and not shared_by_all(common.removesuffix("/.git")):
        found.append(("git", common))
    if rec.cwd and not shared_by_all(rec.cwd):
        found.append(("cwd", rec.host, rec.cwd))
    return found


class _Resolver:
    """Effective groups over one registry and one set of records."""

    def __init__(self, reg: Registry, records: Mapping[str, Agent]) -> None:
        self.reg, self.records = reg, records
        ordered = sorted(reg.groups, key=lambda g: (g.order, g.name))
        self.groups: dict[str, Group] = {g.id: g for g in ordered if not g.archived}
        self.rules = [(g.id, rule) for g in self.groups.values() for rule in g.rules]
        self._direct: dict[str, Assignment | None] = {}
        self._beside: dict[tuple[str, ...], dict[str, str]] | None = None

    def stored(self, ref: str, *sources: str) -> Assignment | None:
        found = self.reg.assign.get(ref)
        if found and found.group in self.groups and (not sources or found.source in sources):
            return found
        return None

    def direct(self, rec: Agent) -> Assignment | None:
        """By hand, else by rule, else what was stored when it was started."""
        ref = ids.ref(rec.host, rec.key)
        if ref not in self._direct:
            self._direct[ref] = (
                self.stored(ref, "manual")
                or self._ruled(rec)
                or self.stored(ref, "inherit", "auto")
            )
        return self._direct[ref]

    def _ruled(self, rec: Agent) -> Assignment | None:
        found = [(gid, rule) for gid, rule in self.rules if matches(rule, rec)]
        if not found:
            return None
        paths = [pair for pair in found if pair[1]["type"] == "cwd_prefix"]
        longest = max(paths, key=lambda pair: len(pair[1]["value"].rstrip("/")), default=None)
        gid, rule = longest or found[0]
        return Assignment(gid, "rule", f"{rule['type']} {rule['value']}", "", "rule")

    def _siblings(self, rec: Agent) -> Assignment | None:
        if self._beside is None:
            self._beside = {}
            for ref, other in self.records.items():
                if other.parent is None and (given := self.direct(other)):
                    for place in _places(other):
                        self._beside.setdefault(place, {})[ref] = given.group
        near: dict[str, str] = {}
        for place in _places(rec):
            near |= self._beside.get(place, {})
        near.pop(ids.ref(rec.host, rec.key), None)
        top = Counter(near.values()).most_common(2)
        if not top or top[0][1] < SIBLING_MIN or (len(top) > 1 and top[0][1] == top[1][1]):
            return None
        return Assignment(top[0][0], "auto", "like the agents beside it", "", "auto")

    def of(self, rec: Agent, depth: int = 0) -> Assignment | None:
        if rec.parent is None:
            return self.direct(rec) or self._siblings(rec)
        ref = ids.ref(rec.host, rec.parent)
        parent = self.records.get(ref)
        if parent is None or depth >= PARENTS_MAX:
            return None
        found = self.of(parent, depth + 1)
        return replace(found, why=f"subagent of {ref}") if found else None


def effective(reg: Registry, rec: Agent, records: Mapping[str, Agent]) -> Assignment | None:
    """`records` maps ref to record for the whole fleet."""
    return _Resolver(reg, records).of(rec)


def annotate(fleet: Fleet, reg: Registry | None = None) -> Fleet:
    """The fleet with each card's group and project, and the groups' rows."""
    from agentctl_core.groups import hub
    from agentctl_core.hosts import fleet as hosts_fleet

    reg = hub.view() if reg is None else reg
    # what the fleet was just read from: a slow machine is not waited for twice
    known = hosts_fleet.records(max_age=math.inf, wait=0.0)
    records = {ids.ref(r.host, r.key): r for r in known}
    resolver = _Resolver(reg, records)
    member = {ref: p.id for p in reg.projects for ref in p.members}
    cards = []
    for card in fleet.cards:
        rec = records.get(card.ref)
        found = resolver.of(rec) if rec else resolver.stored(card.ref)
        group = found.group if found else None
        cards.append(replace(card, group_id=group, project_id=member.get(card.ref)))
    inside: dict[str | None, list[Any]] = {}
    for card in cards:
        inside.setdefault(card.group_id, []).append(card)
    rows = tuple(_row(g, inside.get(g.id, [])) for g in resolver.groups.values())
    return replace(
        fleet,
        cards=tuple(cards),
        groups=rows,
        groups_stale=reg.stale,
        projects=reg.projects,
        projects_rev=reg.projects_rev,
        layout=reg.layout,
        layout_rev=reg.layout_rev,
    )


def _row(group: Group, cards: list[Any]) -> GroupRow:
    return GroupRow(
        id=group.id,
        name=group.name,
        colour=group.colour,
        colour_hex=xterm_hex(group.colour),
        order=group.order,
        collapsed=group.collapsed,
        source=group.source,
        counts=dict(Counter(c.word for c in cards if c.main)),
        dormant=all(c.state == "dead" for c in cards),
        description=group.description,
    )


def xterm_hex(colour: int) -> str:
    """The RGB of an xterm-256 colour."""
    colour = min(max(colour, 0), 255)
    if colour in (7, 8):
        return "#c0c0c0" if colour == 7 else "#808080"
    if colour < 16:  # the eight ANSI colours, then their bright forms
        level = 128 if colour < 8 else 255
        return "#" + "".join(f"{level * (colour >> bit & 1):02x}" for bit in (0, 1, 2))
    if colour >= 232:
        grey = 8 + (colour - 232) * 10
        return f"#{grey:02x}{grey:02x}{grey:02x}"
    levels = (0, 95, 135, 175, 215, 255)
    return "#" + "".join(f"{levels[(colour - 16) // step % 6]:02x}" for step in (36, 6, 1))
