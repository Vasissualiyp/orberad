"""Start an agent into a group and a project: the one start every surface calls."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Any

from agentctl_core.agents import records
from agentctl_core.groups import hub, rules
from agentctl_core.groups.ops import UNGROUPED
from agentctl_core.groups.projects import find_project
from agentctl_core.hosts import fleet, route
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.types import Actor
from agentctl_core.model import ids
from agentctl_core.model.types import Agent, Project, Registry, StartSpec

WHY_MAX = 120


@dataclass(frozen=True)
class StartResult:
    agent: Agent
    group: str | None = None
    project: str | None = None
    join_error: dict[str, Any] | None = None  # {"code", "text"}


def start(spec: StartSpec) -> StartResult:
    """Refuse what names nothing, then start; what fails afterwards is only reported."""
    group = spec.group
    reg = hub.view()
    if not reg.stale:  # an old copy must not refuse anything
        _check(reg, spec, group)
    # the caller goes along in spec.actor: the machine that starts the agent counts its starts
    agent = route.start(replace(spec, join_project=None, group=None))
    join = _Join(spec, agent, reg)
    error = None
    try:
        join.run(group)
    except ActlError as failed:
        error = {"code": failed.code, "text": str(failed)}
    try:
        found = join.effective(join.reg, join.ref)
    except ActlError:
        found = None
    return StartResult(agent, found, join.project, error)


def _wanted(spec: StartSpec) -> str:
    return " ".join((spec.join_project or "").split())  # as project names are stored


def _check(reg: Registry, spec: StartSpec, group: str | None) -> None:
    live = {g.id for g in reg.groups if not g.archived}
    if group not in (None, UNGROUPED) and group not in live:
        raise NotFound(f"no group {group!r}")
    wanted = _wanted(spec)
    if not spec.join_project:
        return
    if spec.actor.agent is None:
        find_project(reg, wanted)
    elif wanted.startswith("p-") and wanted not in {p.id for p in reg.projects}:
        raise NotFound(f"no project {wanted!r}")


class _Join:
    """What follows a start: the writes to the registry, by the program itself."""

    def __init__(self, spec: StartSpec, agent: Agent, reg: Registry) -> None:
        self.agent, self.reg = agent, reg
        self.ref = ids.ref(agent.host, agent.key)
        self.asked, self.wanted = bool(spec.join_project), _wanted(spec)
        self.by_agent = spec.actor.agent is not None
        self.caller = spec.actor.agent if spec.actor.agent != "unknown" else None
        self.core = Actor("core", human=False, agent=self.caller, via=spec.actor.surface)
        self.project: str | None = None
        self._records: dict[str, Agent] | None = None

    def effective(self, reg: Registry, ref: str) -> str | None:
        if self._records is None:
            self._records = {ids.ref(r.host, r.key): r for r in fleet.records()}
            self._records[self.ref] = self.agent
        rec = self._records.get(ref)
        if rec is None:
            stored = reg.assign.get(ref)
            live = {g.id for g in reg.groups if not g.archived}
            return stored.group if stored and stored.group in live else None
        found = rules.effective(reg, rec, self._records)
        return found.group if found else None

    def write(self, op: str, **args: Any) -> None:
        self.reg = hub.apply(op, self.core, None, **args)

    def assign(self, group: str, why: str, source: str = "manual") -> None:
        self.write("set", ids=[self.ref], group=group, source=source, why=why[:WHY_MAX])

    def run(self, group: str | None) -> None:
        theirs = self.effective(self.reg, self.caller) if self.caller else None
        if group == UNGROUPED:
            self.write("set", ids=[self.ref], auto=True)
        elif group is not None:
            self.assign(group, "chosen at start")
        elif theirs:
            self.assign(theirs, f"started by {self.caller}", "inherit")
        if not self.asked:
            if group is None and not theirs:
                self.repository()
            return
        target = group or theirs or UNGROUPED
        try:
            found = find_project(self.reg, self.wanted, group=target if self.by_agent else None)
        except NotFound:
            if not self.by_agent or self.wanted.startswith("p-"):
                raise
            self.create(target, theirs or UNGROUPED)
        else:
            self.add(found, group)

    def add(self, project: Project, group: str | None) -> None:
        self.write("project", action="add", project=project.id, members=[self.ref])
        self.project = project.id
        if group is None and project.group != UNGROUPED:
            self.assign(project.group, f"joined {project.id} at start")

    def create(self, target: str, callers_group: str) -> None:
        together = self.caller is not None and callers_group == target
        members = [self.caller, self.ref] if together else [self.ref]
        args: dict[str, Any] = {"name": self.wanted, "group": target, "members": members}
        if together:
            args["master"] = self.caller
        try:
            self.write("project", action="new", **args)
        except Refused as error:
            if error.code != "bad_request":
                raise
            self.reg = hub.view()  # another start may have made it just now
            try:
                made = find_project(self.reg, self.wanted, group=target)
            except ActlError:
                raise error from None
            self.add(made, target)
        else:
            self.project = next(p.id for p in self.reg.projects if self.ref in p.members)

    def repository(self) -> None:
        """An agent nothing else places joins the group named after its repository."""
        common = rules.git_common(self.agent).rstrip("/")
        directory = PurePosixPath(common).parent
        if (
            not records.context().config.get("groups.auto", True)
            or self.reg.stale
            or not common.endswith("/.git")
            or rules.shared_by_all(str(directory))
            or self.effective(self.reg, self.ref)
        ):
            return
        try:  # nobody asked for this, so a refusal is not an error of the start
            if not self.join_named(directory.name):
                rule = {"type": "git_common", "host": "*", "value": common}
                try:
                    self.write("new", name=directory.name, source="auto", rules=[rule])
                except Refused as error:
                    if error.code != "bad_request":
                        raise
                    self.reg = hub.view()
                    self.join_named(directory.name)
        except Refused:
            return

    def join_named(self, name: str) -> bool:
        wanted = " ".join(name.split()).casefold()
        for group in self.reg.groups:
            if not group.archived and group.name.casefold() == wanted:
                self.assign(group.id, "same repository name", "auto")
                return True
        return False
