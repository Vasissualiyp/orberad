"""Named sets of agents inside a group.

An agent is in at most one project, and a project without a member is removed."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.groups.args import bad, colour_of, flag, id_list, name_of, take
from agentctl_core.groups.ops import UNGROUPED, Work, drop_project, free_id, group_of, records_of
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import Actor, Agent, Project, Registry

# action -> (required arguments, optional ones), beside "action" itself
ACTIONS = {
    "new": ("name group members", "master"),
    "rename": ("project name", "colour"),
    "add": ("project members", ""),
    "remove": ("project members", ""),
    "rm": ("project", ""),
    "collapse": ("project", "collapsed"),
    "collapse_many": ("projects", "collapsed"),
    "master": ("project master", ""),
    "move": ("project group", ""),
}
PROJECTS_MAX = 200
MEMBERS_MAX = 100

Find = Callable[[str], Agent]


def apply_project(
    work: Work, args: Mapping[str, Any], *, now: str, actor: Actor, find: Find
) -> None:
    """The `project` operation; called by `ops.apply_op`."""
    action = args.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        raise bad(f"a project action is one of {', '.join(ACTIONS)}")
    required, optional = ACTIONS[action]
    take(args, f"project {action}", f"action {required}", optional)
    if action == "new":
        _new(work, args, find, now)
    elif action == "collapse_many":
        _collapse_many(work, args)
    else:
        _ON_ONE[action](work, _project_of(work, args["project"]), args, find)


def join(
    registry: Registry, project_id: str, members: Sequence[str]
) -> tuple[Registry, tuple[str, ...]]:
    """`members` in the project and in no other; also the ids of the projects that emptied."""
    return _apart(registry, lambda work: _join(work, _project_of(work, project_id), members))


def take_out(
    registry: Registry, members: Sequence[str], keep: str | None = None
) -> tuple[Registry, tuple[str, ...]]:
    """`members` in no project but `keep`; also the ids of the projects that emptied."""
    return _apart(registry, lambda work: _take_out(work, members, keep))


def find_project(registry: Registry, wanted: str, *, group: str | None = None) -> Project:
    """The project a start names, by id or else by a name only one has, with room for one more."""
    found = [p for p in registry.projects if p.id == wanted] or [
        p
        for p in registry.projects
        if p.name.lower() == wanted.lower() and group in (None, p.group)
    ]
    if not found:
        raise NotFound(f"no project {wanted!r}")
    if len(found) > 1:
        raise bad(f"several projects are named {wanted!r}: give the id")
    if len(found[0].members) >= MEMBERS_MAX:
        raise bad(f"a project holds at most {MEMBERS_MAX} agents")
    return found[0]


def _apart(registry: Registry, change: Callable[[Work], None]) -> tuple[Registry, tuple[str, ...]]:
    """`change` on the projects of a registry alone; revisions stay the caller's."""
    work = Work({}, {}, {p.id: p for p in registry.projects}, dict(registry.layout), {})
    change(work)
    changed = replace(registry, projects=tuple(work.projects.values()), layout=work.layout)
    return changed, tuple(work.gone)


def _project_of(work: Work, pid: Any) -> Project:
    project = work.projects.get(pid) if isinstance(pid, str) else None
    if project is None:
        raise NotFound(f"no project {pid!r}")
    return project


def _put(work: Work, project: Project, **fields: Any) -> None:
    work.projects[project.id] = replace(project, **fields)


def _leave(work: Work, project: Project, left: tuple[str, ...]) -> None:
    if not left:
        drop_project(work, project.id)
        return
    master = project.master if project.master in left else None
    _put(work, project, members=left, master=master)


def _take_out(work: Work, members: Sequence[str], keep: str | None = None) -> None:
    for project in list(work.projects.values()):
        left = tuple(m for m in project.members if m not in members)
        if project.id != keep and left != project.members:
            _leave(work, project, left)


def _join(work: Work, project: Project, members: Sequence[str]) -> None:
    new = [m for m in dict.fromkeys(members) if m not in project.members]
    if len(project.members) + len(new) > MEMBERS_MAX:
        raise bad(f"a project holds at most {MEMBERS_MAX} agents")
    _take_out(work, new, keep=project.id)
    _put(work, project, members=(*project.members, *new))


def _joiners(find: Find, value: Any, name: str) -> list[str]:
    """Refs of agents that may be put into a project."""
    found = records_of(find, value, name, MEMBERS_MAX)
    if any(rec.parent for rec in found.values()):
        raise Refused("subagent", "a subagent belongs to its agent's project")
    return list(found)


def _target_group(work: Work, gid: Any) -> str:
    return UNGROUPED if gid == UNGROUPED else group_of(work, gid).id


def _free_name(work: Work, value: Any, gid: str, keep: str | None = None) -> str:
    name = name_of(value, "a project name")
    if any(
        p.id != keep and p.group == gid and p.name.lower() == name.lower()
        for p in work.projects.values()
    ):
        raise bad(f"project {name} already exists in that group")
    return name


def _new(work: Work, args: Mapping[str, Any], find: Find, now: str) -> None:
    gid = _target_group(work, args["group"])
    name = _free_name(work, args["name"], gid)
    members = _joiners(find, args["members"], "members")
    master = args.get("master")
    if master is not None:
        master = _joiners(find, [master], "master")[0]
        if master not in members:
            raise bad("the master must be a member of the project")
    if len(work.projects) >= PROJECTS_MAX:
        raise bad(f"at most {PROJECTS_MAX} projects")
    _take_out(work, members)
    pid = free_id("p", name, set(work.projects) | set(work.gone))
    work.projects[pid] = Project(pid, name, gid, tuple(members), master=master, created=now)


def _rename(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    colour = args.get("colour")
    if colour is None:
        colour = project.colour
    else:
        colour = None if colour == "inherit" else colour_of(colour)
    name = _free_name(work, args["name"], project.group, keep=project.id)
    _put(work, project, name=name, colour=colour)


def _add(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    _join(work, project, _joiners(find, args["members"], "members"))


def _remove(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    # A member is taken out by its ref alone, because its record may be deleted already.
    asked = id_list(args["members"], "members", MEMBERS_MAX)
    others = [ref for ref in asked if ref not in project.members]
    found = records_of(find, others, "members", MEMBERS_MAX) if others else {}
    gone = {*asked, *found}
    _leave(work, project, tuple(m for m in project.members if m not in gone))


def _rm(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    drop_project(work, project.id)


def _collapse(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    _put(work, project, collapsed=flag(args, "collapsed", True))


def _collapse_many(work: Work, args: Mapping[str, Any]) -> None:
    collapsed = flag(args, "collapsed", True)
    # Ids that are gone are passed over: the button acts on what is still there.
    for pid in id_list(args["projects"], "projects", PROJECTS_MAX):
        if pid in work.projects:
            _put(work, work.projects[pid], collapsed=collapsed)


def _master(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    master = args["master"]
    if master is not None:
        master = _joiners(find, [master], "master")[0]
        _join(work, project, [master])
    _put(work, work.projects[project.id], master=master)


def _move(work: Work, project: Project, args: Mapping[str, Any], find: Find) -> None:
    gid = _target_group(work, args["group"])
    _free_name(work, project.name, gid, keep=project.id)
    _put(work, project, group=gid)


_ON_ONE: dict[str, Callable[[Work, Project, Mapping[str, Any], Find], None]] = {
    "rename": _rename,
    "add": _add,
    "remove": _remove,
    "rm": _rm,
    "collapse": _collapse,
    "master": _master,
    "move": _move,
}
