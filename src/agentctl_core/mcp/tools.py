"""The table of tools, and the tools that only read."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from typing import Any

from agentctl_core import agents, groups
from agentctl_core.agents import records
from agentctl_core.hosts import fleet, route
from agentctl_core.hosts.reach import ref_of
from agentctl_core.kernel.contrib import McpTool
from agentctl_core.kernel.errors import ActlError, Ambiguous, NotFound, Refused
from agentctl_core.kernel.paths import expand_user
from agentctl_core.mcp import history, results, schema, writes
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.card import card_of
from agentctl_core.model.types import ATTENTION_STATES, Fleet

__all__ = ["CORE", "install", "installed"]

LIMIT = 50
WAIT_DEFAULT_S = 50  # some harnesses end a tool call after 60 s
WAIT_EVERY_S = 3.0
WAIT_SLICE_S = 0.2  # how soon a cancelled wait notices


def _view(*, everything: bool) -> Fleet:
    return groups.annotate(fleet.snapshot(all=everything))


def resolve(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    try:
        refs = [ref_of(route.resolve(args["query"]))]
    except Ambiguous as error:
        refs = list(error.candidates)
    cards = {card.ref: card for card in _view(everything=True).cards}
    found = []
    for ref in refs:
        if ref not in cards:
            try:
                cards[ref] = card_of(route.resolve(ref))
            except ActlError:
                found.append({"ref": ref})
                continue
        found.append(results.row(cards[ref]))
    return {"matches": found}


def list_agents(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    everything = args.get("all", False)
    view = _view(everything=everything)
    cards = list(view.cards)
    if "group" in args:
        wanted = args["group"].casefold()
        chosen = {g.id for g in view.groups if wanted in (g.id.casefold(), g.name.casefold())}
        cards = [c for c in cards if c.group_id in chosen or c.group_id == args["group"]]
    if "host" in args:
        cards = [c for c in cards if c.host == args["host"]]
    shown = [c for c in cards if everything or (c.main and c.state != "dead")]
    shown = shown[: args.get("limit", LIMIT)]
    return {
        "agents": [results.row(c) for c in shown],
        "hidden": len(cards) - len(shown) + view.hidden_count,
        "stale_hosts": [h.name for h in view.hosts if h.stale or not h.up],
        "note": results.DATA_NOTE,
    }


def context(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    rec = route.resolve(args["ref"])
    ref = ref_of(rec)
    page = route.transcript(ref, actor=caller.actor, limit=200)
    head = results.compact({"ref": ref, "name": rec.name, "state": rec.state})
    return results.Ready(head, **results.turns(page, args.get("chars", results.CTX_DEFAULT)))


def sessions(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    wanted = {key: args.get(key) for key in ("kind", "cwd", "query")}
    return results.compact(route.sessions(host=None, limit=args.get("limit", 20), **wanted))


def show_groups(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    registry = groups.view()
    view = groups.annotate(fleet.snapshot(), registry)
    live = [c for c in view.cards if c.main and c.state != "dead"]
    known = {g.id for g in registry.groups}

    def row(gid: str | None, **fields: Any) -> dict[str, Any]:
        projects = [
            {"id": p.id, "name": p.name, "members": list(p.members), "master": p.master}
            for p in registry.projects
            if (p.group if p.group in known else None) == gid
        ]
        members = [c.ref for c in live if c.group_id == gid]
        return {**fields, "members": members, "projects": projects}

    ordered = sorted(registry.groups, key=lambda g: (g.order, g.name))
    return {
        "rev": registry.rev,
        "stale": registry.stale or view.groups_stale,
        "groups": [row(g.id, id=g.id, name=g.name) for g in ordered],
        "ungrouped": row(None),  # agents and projects in no group
    }


def _ready(until: str, state: str, since: str, first: str) -> bool:
    if until == "stop":
        return state != "working"
    if until == "attention":
        return state in ATTENTION_STATES
    return state == "dead" if until == "dead" else since != first


def wait(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    refs = [ref_of(route.resolve(ref)) for ref in args["refs"]]
    until = args.get("until", "stop")
    clock = records.context().clock
    deadline = clock.now() + args.get("timeout_s", WAIT_DEFAULT_S)
    first: dict[str, str] = {}
    while True:
        ready = []
        for ref in refs:
            try:
                left = max(fleet.EARLY_S, deadline - clock.now())
                rec = route.get(ref, max_age=2, wait=left)
            except NotFound:  # its record was removed meanwhile: it has ended
                ready.append({"ref": ref, "state": "dead"})
                continue
            except Refused as error:
                if error.code != "host_down":
                    raise
                continue  # its machine does not answer now: nothing is known to have changed
            since = first.setdefault(ref, rec.state_since)
            if _ready(until, rec.state, rec.state_since, since):
                ready.append({"ref": ref, "state": rec.state})
        cancelled = caller.cancelled is not None and caller.cancelled.is_set()
        if ready or cancelled or clock.now() >= deadline:
            return {"ready": ready, "timed_out": not ready}
        until_next = min(clock.now() + WAIT_EVERY_S, deadline)
        while clock.now() < until_next:
            if caller.cancelled is not None and caller.cancelled.is_set():
                break
            clock.sleep(min(WAIT_SLICE_S, until_next - clock.now()))


def publish_file(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    if caller.record is None:
        raise Refused("human_only", "only an agent started by actl can publish into its outbox")
    # a relative path starts where the agent works, not where this server happens to run
    path = os.path.join(caller.record.cwd, expand_user(args["path"]))
    done = agents.outbox_publish(path, actor=caller.actor)
    return results.compact({key: done[key] for key in ("name", "bytes", "rel")})


def _text(most: int, least: int = 0) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string", "maxLength": most}
    return {**out, "minLength": least} if least else out


def _int(least: int, most: int, default: int) -> dict[str, Any]:
    return {"type": "integer", "minimum": least, "maximum": most, "default": default}


def _one_of(*values: str) -> dict[str, Any]:
    return {"type": "string", "enum": list(values)}


def _args(required: str = "", **properties: Any) -> dict[str, Any]:
    out = {"type": "object", "properties": properties, "additionalProperties": False}
    return {**out, "required": required.split()} if required else out


REF = _text(200, 1)
FLAG = {"type": "boolean"}
PROMPT = _text(4000, 1)
STARTED = {"ref": REF, "prompt": _text(4000)}
GROUP_OPS = _one_of("set", "new", "rename", "merge", "rm", "describe", "rule", "project")


def _tool(name: str, rails: str, handler: Any, description: str, args: dict) -> McpTool:
    return McpTool(f"fleet_{name}", args, handler, rails, description)


CORE: tuple[McpTool, ...] = (
    _tool("resolve", "read", resolve, "Find agents by ref or name.", _args("query", query=REF)),
    _tool(
        "list",
        "read",
        list_agents,
        "List agents, optionally by group or host.",
        _args(group=_text(80), host=_text(64), all=FLAG, limit=_int(1, 200, LIMIT)),
    ),
    _tool(
        "context",
        "read",
        context,
        "Read an agent's recent conversation.",
        _args("ref", ref=REF, chars=_int(1000, results.CTX_MAX, results.CTX_DEFAULT)),
    ),
    _tool(
        "send",
        "send",
        writes.send,
        "Send a message to another agent.",
        _args("ref text", ref=REF, text=PROMPT),
    ),
    _tool(
        "sessions",
        "read",
        sessions,
        "List past sessions that can be resumed.",
        _args(kind=_text(40), cwd=_text(400), query=_text(200), limit=_int(1, 50, 20)),
    ),
    _tool("groups", "read", show_groups, "Show groups and projects with their members.", _args()),
    _tool(
        "group",
        "read",
        writes.group,
        "Change groups or projects (merge and rm need confirm).",
        _args(
            "op args",
            op=GROUP_OPS,
            args={"type": "object"},
            expect_rev={"type": "integer"},
            confirm=FLAG,
        ),
    ),
    _tool(
        "spawn",
        "start",
        writes.spawn,
        "Start a worker agent; it belongs to you.",
        _args(
            "prompt",
            prompt=PROMPT,
            cwd=_text(400),
            kind=_text(40),
            host=_text(64),
            model=_text(80),
            name=_text(40),
            group=_text(80),
            join_project=_text(80),
        ),
    ),
    _tool(
        "duplicate",
        "start",
        writes.duplicate,
        "Start a copy of an agent's conversation.",
        _args("ref", **STARTED),
    ),
    _tool(
        "handoff",
        "start",
        writes.handoff,
        "Hand an agent's work to a fresh agent.",
        _args("ref", **STARTED),
    ),
    _tool(
        "wait",
        "read",
        wait,
        "Wait until agents stop, need attention, end or change; call again if timed_out.",
        _args(
            "refs",
            refs={"type": "array", "items": REF, "minItems": 1, "maxItems": 20},
            until={**_one_of("stop", "attention", "dead", "change"), "default": "stop"},
            timeout_s=_int(1, 600, WAIT_DEFAULT_S),
        ),
    ),
    _tool(
        "mark",
        "mark",
        writes.mark,
        "Mark yourself or your worker done, idle or working.",
        _args(
            "state",
            ref=REF,
            state={"type": ["string", "null"], "enum": ["done", "idle", "working", None]},
        ),
    ),
    _tool(
        "cleanup",
        "read",
        writes.cleanup,
        "List or remove your dead workers (dry run first).",
        _args(dry_run=FLAG, confirm=FLAG, limit=_int(1, 60, 60), host=_text(64)),
    ),
    _tool("kill", "kill", writes.kill, "End a worker you started.", _args("ref", ref=REF)),
    _tool(
        "rename",
        "name",
        writes.rename,
        "Rename yourself or your worker.",
        _args("name", ref=REF, name={"type": ["string", "null"], "maxLength": 40}),
    ),
    _tool(
        "history",
        "read",
        history.handler,
        "Search past conversations, or read the fleet's history.",
        history.SCHEMA,
    ),
    _tool(
        "publish_file",
        "read",
        publish_file,
        "Give the person a file in their chat.",
        _args("path", path=_text(400, 1)),
    ),
)

_installed = CORE


def installed() -> tuple[McpTool, ...]:
    return _installed


def install(items: Iterable[McpTool]) -> None:
    """Take the tools of core.mcp_tools; one that cannot be served is left out and reported."""
    global _installed  # noqa: PLW0603 - filled once, after boot
    found: dict[str, McpTool] = {}
    for tool in items:
        try:
            if tool.name in found:
                raise ValueError("the name is taken")
            schema.validate_schema(tool.schema)
            if tool.schema.get("type") != "object":
                raise ValueError("the arguments must be an object")
        except (ValueError, TypeError, AttributeError) as error:
            print(f"actl mcp: tool {tool.name!r} left out: {error}", file=sys.stderr)
            continue
        found[tool.name] = tool
    _installed = tuple(found.values())
