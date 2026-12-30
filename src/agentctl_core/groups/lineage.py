"""What the agent operations leave to their callers: what deleting, handing off and duplicating
mean for groups and projects, on any machine. A group that cannot be written never fails the
operation, which has happened by then."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from agentctl_core.groups import hub
from agentctl_core.groups.ops import IDS_MAX
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import ActlError
from agentctl_core.model import ids
from agentctl_core.model.types import (
    Actor,
    Agent,
    DeleteResult,
    DuplicateSpec,
    HandoffSpec,
    Registry,
)

CORE = Actor("core", human=False)
log = logging.getLogger("actl.groups")


def _view() -> Registry | None:
    try:
        return hub.view()
    except (ActlError, OSError) as error:
        log.debug("groups not read: %s", error)
        return None


def _write(op: str, *, look_up: bool = True, **args: Any) -> Registry | None:
    try:
        return hub.apply_after(op, CORE, args, look_up=look_up)
    except (ActlError, OSError) as error:
        log.debug("group %s not written: %s", op, error)
        return None


def forget(refs: Sequence[str]) -> None:
    """Deleted agents leave their stored assignment and their projects."""
    wanted = list(dict.fromkeys(refs))
    for start in range(0, len(wanted), IDS_MAX):
        batch = wanted[start : start + IDS_MAX]
        reg = _write("set", look_up=False, ids=batch, auto=True) or _view()
        # A stale registry: the hub is away. The move is kept for it, its gc repairs the projects.
        if reg is None or reg.stale:
            continue
        for project in reg.projects:
            if members := [ref for ref in batch if ref in project.members]:
                args = {"action": "remove", "project": project.id, "members": members}
                _write("project", look_up=False, **args)


def follow(new_ref: str, source_ref: str) -> None:
    """The new agent gets what is stored for its source; rules apply by themselves."""
    reg = _view()
    if reg is None:
        return
    if (stored := reg.assign.get(source_ref)) is not None:
        args: dict[str, Any] = {"group": stored.group, "source": "inherit", "why": "handoff"}
        written = _write("set", ids=[new_ref], **args)
        reg = written if written is not None and written.stale else reg
    project = next((p for p in reg.projects if source_ref in p.members), None)
    if project is not None and not reg.stale:  # a hub that is away is not waited for
        _write("project", action="add", project=project.id, members=[new_ref])


def delete(ref: str, *, actor: Actor, expect_since: str | None = None) -> str:
    gone = route.delete(ref, actor=actor, expect_since=expect_since)
    forget([gone])
    return gone


def delete_dead(
    refs: Sequence[str], *, actor: Actor, dry_run: bool = False
) -> tuple[DeleteResult, ...]:
    results = route.delete_dead(refs, actor=actor, dry_run=dry_run)
    if not dry_run:
        forget([result.ref for result in results if result.deleted])
    return results


def handoff(ref: str, spec: HandoffSpec, *, actor: Actor) -> Agent:
    source = _full(route.resolve(ref))
    new = route.handoff(source, spec, actor=actor)
    follow(_full(new), source)
    return new


def duplicate(ref: str, spec: DuplicateSpec, *, actor: Actor) -> Agent:
    source = _full(route.resolve(ref))
    new = route.duplicate(source, spec, actor=actor)
    follow(_full(new), source)
    return new


def _full(rec: Agent) -> str:
    return ids.ref(rec.host, rec.key)
