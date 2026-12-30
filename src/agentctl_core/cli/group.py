"""`actl group`: groups, their rules and projects, by name."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from typing import Any, TextIO

from agentctl_core import groups
from agentctl_core.agents import rails, rates
from agentctl_core.cli import fields, ls, output
from agentctl_core.hosts import fleet, inventory, route
from agentctl_core.kernel.errors import Ambiguous, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Group, Project, Registry

UNGROUPED = "__none"


def group_id(reg: Registry, text: str) -> str:
    """An id in reg.groups, or the one group of that name; "-" is "no group", for the operations
    that take it (the others refuse it)."""
    return UNGROUPED if text == "-" else _named(reg, reg.groups, text, "group")


def project_id(reg: Registry, text: str) -> str:
    return _named(reg, reg.projects, text, "project")


def _named(reg: Registry, items: Sequence[Group | Project], text: str, what: str) -> str:
    """An id equal to `text`; else the id whose name equals it, without case and with whitespace
    collapsed."""
    if any(item.id == text for item in items):
        return text
    wanted = " ".join(text.split()).casefold()
    found = tuple(i.id for i in items if " ".join(i.name.split()).casefold() == wanted)
    if len(found) == 1:
        return found[0]
    if found:
        message = f"{text!r} names several {what}s: {', '.join(found)}"
        raise Ambiguous(message, found)
    old = " (in an old copy: the hub does not answer)" if reg.stale else ""
    raise NotFound(f"no {what} {text!r}{old}")


def refs(texts: Sequence[str]) -> list[str]:
    """Each agent as "host/key": the hub resolves only what it is given."""
    found = (route.resolve(text) for text in texts)
    return [ids.ref(rec.host, rec.key) for rec in found]


def _colour(text: str) -> int | str:
    return text if text == "inherit" else int(text)


def _words(text: str) -> list[str]:
    return [word.strip() for word in text.split(",") if word.strip()]


def _new(args: argparse.Namespace) -> dict[str, Any]:
    given = {"colour": args.colour, "description": args.description}
    return {"name": args.name, **{k: v for k, v in given.items() if v is not None}}


def _set(args: argparse.Namespace) -> dict[str, Any]:
    more = {"remember": True} if args.remember else {}
    if args.auto:
        return {"ids": refs(args.items), "auto": True, **more}
    if len(args.items) < 2:
        raise Refused("bad_request", "group set needs a group and at least one agent")
    group = group_id(groups.view(), args.items[0])
    return {"ids": refs(args.items[1:]), "group": group, **more}


def _group(args: argparse.Namespace) -> str:
    return group_id(groups.view(), args.group)


def _rename(args: argparse.Namespace) -> dict[str, Any]:
    more = {} if args.colour is None else {"colour": args.colour}
    return {"group": _group(args), "new_name": args.new_name, **more}


def _merge(args: argparse.Namespace) -> dict[str, Any]:
    reg = groups.view()
    return {"from_group": group_id(reg, args.group), "into": group_id(reg, args.into)}


def _rule(args: argparse.Namespace) -> dict[str, Any]:
    rule = {"type": args.type, "value": args.value}
    if args.rule_host is not None:
        rule["host"] = args.rule_host
    return {"group": _group(args), "action": args.action, "rule": rule}


def _describe(args: argparse.Namespace) -> dict[str, Any]:
    given: dict[str, Any] = {}
    if args.description is not None:
        given["description"] = args.description
    if args.keywords is not None:
        given["keywords"] = _words(args.keywords)
    return {"group": _group(args), **given}


def _project(args: argparse.Namespace) -> dict[str, Any]:
    action = args.action
    if action == "new":
        out = {"name": args.name, "group": _group(args), "members": refs(args.refs)}
        if args.master is not None:
            out["master"] = refs([args.master])[0]
        return {"action": action, **out}
    reg = groups.view()
    out = {"action": action, "project": project_id(reg, args.project)}
    if action == "rename":
        out["name"] = args.name
        if args.colour is not None:
            out["colour"] = args.colour
    elif action == "add":
        out["members"] = refs(args.refs)
    elif action == "remove":
        # a member whose record is gone resolves nowhere, and must still be removable
        members = next(p.members for p in reg.projects if p.id == out["project"])
        out["members"] = [text if text in members else refs([text])[0] for text in args.refs]
    elif action == "collapse":
        out["collapsed"] = not args.open
    elif action == "master":
        out["master"] = None if args.ref == "-" else refs([args.ref])[0]
    elif action == "move":
        out["group"] = group_id(reg, args.group)
    return out


# the command -> the arguments of its operation (contract 9.1)
ARGUMENTS: dict[str, Callable[[argparse.Namespace], dict[str, Any]]] = {
    "new": _new,
    "set": _set,
    "rename": _rename,
    "merge": _merge,
    "rm": lambda a: {"group": _group(a), "yes": True},
    "rule": _rule,
    "order": lambda a: {"group": _group(a), "n": a.n},
    "reorder": lambda a: {"ids": [group_id(groups.view(), g) for g in a.groups]},
    "describe": _describe,
    "project": _project,
}

GROUP = fields.opt("group", metavar="GROUP", help="id or name")
PROJECT = fields.opt("project", metavar="PROJECT", help="id or name")
NAME = fields.opt("name", metavar="NAME")
REFS = fields.opt("refs", metavar="REF", nargs="+")
COLOUR = fields.opt("--colour", type=int, help="0 to 255")
DESCRIPTION = fields.opt("--description")
_opt = fields.opt

# command -> (help, arguments)
COMMANDS = {
    "ls": ("list the groups",),
    "show": ("one group: its rules, agents and projects", GROUP),
    "new": ("create a group", NAME, COLOUR, DESCRIPTION),
    "set": (
        "move agents: GROUP REF..., or --auto REF...",
        _opt("items", metavar="GROUP|REF", nargs="+"),
        _opt("--auto", action="store_true", help="let the rules decide again"),
        _opt("--remember", action="store_true", help="add rules for these agents"),
    ),
    "rename": ("rename a group", GROUP, _opt("new_name", metavar="NEW"), COLOUR),
    "merge": ("merge a group into another", _opt("group", metavar="FROM"), _opt("into")),
    "rm": ("remove a group", GROUP, _opt("--yes", action="store_true", help="do not ask")),
    "rule": (
        "add or remove a rule",
        GROUP,
        _opt("action", choices=("add", "rm")),
        _opt("type", metavar="TYPE", help="git_common, cwd_prefix or project"),
        _opt("value", metavar="VALUE"),
        _opt("--host", dest="rule_host", help="only on this machine"),
    ),
    "order": ("set a group's place", GROUP, _opt("n", metavar="N", type=int)),
    "reorder": ("put groups first, in this order", _opt("groups", nargs="+", metavar="GROUP")),
    "describe": ("describe a group", GROUP, DESCRIPTION, _opt("--keywords", metavar="A,B")),
    "project": ("named sets of agents inside a group",),
    "sync": ("send the moves kept while the hub was away",),
}
_TO_GROUP = _opt("group", metavar="GROUP", help='id or name; "-" for none')
PROJECT_COMMANDS = {
    "new": ("create a project", NAME, _TO_GROUP, REFS, _opt("--master", metavar="REF")),
    "rename": (
        "rename a project",
        PROJECT,
        NAME,
        _opt("--colour", type=_colour, help="0 to 255, or inherit"),
    ),
    "add": ("add agents", PROJECT, REFS),
    "remove": ("take agents out", PROJECT, REFS),
    "rm": ("remove a project", PROJECT),
    "collapse": ("fold a project", PROJECT, _opt("--open", action="store_true")),
    "master": ('set the master ("-" for none)', PROJECT, _opt("ref", metavar="REF")),
    "move": ("move a project to a group", PROJECT, _TO_GROUP),
}


def _declare(parser: argparse.ArgumentParser, dest: str, commands: dict) -> dict:
    actions = parser.add_subparsers(dest=dest, required=True, parser_class=type(parser))
    found = {}
    for name, (text, *options) in commands.items():
        found[name] = actions.add_parser(name, help=text)
        for flags, how in options:
            found[name].add_argument(*flags, **how)
    return found


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        declared = _declare(parser, "op", COMMANDS)
        _declare(declared["project"], "action", PROJECT_COMMANDS)

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.op == "ls":
            return _list(args, out)
        if args.op == "show":
            return _show(args, out)
        if args.op == "sync":
            return _sync(args, out)
        if args.op == "rm" and not args.yes:
            reg = groups.view()
            gid = group_id(reg, args.group)
            name = next((g.name for g in reg.groups if g.id == gid), gid)
            question = f"Remove group {output.clean(name)}? Its agents become ungrouped."
            if not fields.confirm(question):
                return fields.cancelled(args, "not removed")
        arguments = ARGUMENTS[args.op](args)
        actor = rails.cli_actor()
        rates.take_by("group", actor)
        reg = groups.apply(args.op, actor, None, **arguments)
        line = f"ok: {args.op} (rev {reg.rev})"
        if args.op == "set" and reg.stale and groups.hub.hub() != inventory.own():
            line = (
                "queued: the hub does not answer; "
                "the move is sent when it is back (actl group sync)"
            )
        return fields.emit(args, out, {"registry": reg}, [line])


def _list(args: argparse.Namespace, out: TextIO) -> int:
    seen = ls.fleet_view()
    live = [card for card in seen.cards if card.main and card.state != "dead"]
    table = [("NAME", "ID", "AGENTS", "PROJECTS")]
    for row in seen.groups:
        agents = sum(card.group_id == row.id for card in live)
        projects = sum(p.group == row.id for p in seen.projects)
        table.append((output.clean(row.name), row.id, str(agents), str(projects)))
    ungrouped = sum(card.group_id is None for card in live)
    lines = [*(ls.columns(table) if seen.groups else []), f"ungrouped: {ungrouped}"]
    if seen.groups_stale:
        lines.append(f"(a copy from {groups.hub.hub()}, which does not answer)")
    data = {
        "groups": seen.groups,
        "projects": seen.projects,
        "ungrouped": ungrouped,
        "stale": seen.groups_stale,
    }
    return fields.emit(args, out, data, lines)


def _show(args: argparse.Namespace, out: TextIO) -> int:
    reg = groups.view()
    gid = group_id(reg, args.group)
    group = next((g for g in reg.groups if g.id == gid), None)
    if group is None:
        raise NotFound(f"no group {args.group!r}")
    cards = [c for c in ls.fleet_view().cards if c.main and c.group_id == gid]
    projects = [p for p in reg.projects if p.group == gid]
    data = {"group": group, "cards": cards, "projects": projects}
    lines = [f"{output.clean(group.name)} ({group.id})"]
    if group.description:
        lines.append(output.clean(group.description))
    lines.append("rules:" if group.rules else "rules: none")
    for rule in group.rules:
        text = f"  {rule['type']} {rule['value']}"
        if rule.get("host", "*") != "*":
            text += f"  (on {rule['host']})"
        lines.append(output.clean(text))
    lines.append("agents:" if cards else "agents: none")
    lines += [f"  {line}" for line in ls.columns([ls.row(c) for c in cards])] if cards else []
    lines.append("projects:" if projects else "projects: none")
    for project in projects:
        master = f", master {project.master}" if project.master else ""
        lines.append(output.clean(f"  {project.name} ({project.id}){master}"))
        lines += [output.clean(f"    {ref}") for ref in project.members]
    return fields.emit(args, out, data, lines)


def _sync(args: argparse.Namespace, out: TextIO) -> int:
    hub = groups.hub.hub()
    if hub == inventory.own():
        return fields.emit(args, out, {"sent": 0}, ["this machine holds the groups"])
    fleet.touch(hub)
    sent = groups.hub.replay()
    if left := groups.hub.pending():
        message = f"sent {sent} kept moves, {left} still kept: {hub} does not answer"
        raise Refused("host_down", message, host=hub, sent=sent, left=left)
    groups.view()  # so that this machine's copy is the new one
    return fields.emit(args, out, {"sent": sent}, [f"sent {sent} kept moves"])
