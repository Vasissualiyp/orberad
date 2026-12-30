"""The tools that change something: messages, starts, marks, groups and endings.

Each handler is `handler(arguments, caller)`; the arguments have passed the tool's schema.
"""

from __future__ import annotations

from typing import Any

from agentctl_core import groups
from agentctl_core.agents import rates, records
from agentctl_core.groups import lineage
from agentctl_core.hosts import route, sweep
from agentctl_core.hosts.reach import ref_of
from agentctl_core.kernel.errors import Refused
from agentctl_core.mcp import identity, results
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Agent, DuplicateSpec, HandoffSpec, StartSpec

# What a model may not put into the arguments of a group change.
RESERVED = ("source", "why", "op", "actor", "expect_rev")


def _own(ref: str | None, caller: Caller) -> Agent:
    """The record of `ref` (default: the caller) when it is the caller or one of its workers."""
    if ref is None and caller.ref is None:
        raise Refused("not_yours", "you are not a known agent")
    rec = route.resolve(ref or caller.ref)
    mine = caller.ref is not None and rec.spawned_by == caller.ref
    if not mine and ref_of(rec) != caller.ref:
        raise Refused("not_yours", "only yourself and the workers you started")
    return rec


def _take_start() -> None:
    cap = records.context().config.get("mcp.starts_per_day", 0)
    if type(cap) is not int:
        raise Refused("bad_request", "[mcp] starts_per_day in the config must be a whole number")
    rates.take_start(cap)


def send(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    rec = route.resolve(args["ref"])
    target = ref_of(rec)
    if target == caller.ref:
        raise Refused("bad_request", "you cannot message yourself")
    if rec.parent:
        raise Refused("subagent", "a subagent is reached through the agent that owns it")
    if rec.state == "needs_permission":
        raise Refused("permission_pending", "it is waiting on a permission prompt")
    rates.take_message(caller.actor, target)
    text = identity.stamp(caller, args["text"])
    after = route.send(target, text, actor=caller.actor)
    return {"ref": target, "state": after.state}


def spawn(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    record = caller.record
    cwd = args.get("cwd") or (record.cwd if record else "")
    if not cwd:
        raise Refused("bad_request", "give cwd")
    names = ("prompt", "host", "model", "name", "join_project", "group")
    fields = {key: args.get(key) for key in names}
    kind = args.get("kind") or (record.kind if record else "claude")
    _take_start()
    spec = StartSpec(kind=kind, cwd=cwd, actor=caller.actor, origin="mcp", **fields)
    done = groups.start(spec)
    return {
        "ref": ref_of(done.agent),
        "name": done.agent.name,
        "host": done.agent.host,
        "group": done.group,
        "project": done.project,
        "join_error": done.join_error,
    }


def _started(rec: Agent) -> dict[str, Any]:
    return {"ref": ref_of(rec), "name": rec.name, "host": rec.host, "state": rec.state}


def duplicate(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    ref = ref_of(route.resolve(args["ref"]))
    _take_start()

    spec = DuplicateSpec(prompt=args.get("prompt"))
    return _started(lineage.duplicate(ref, spec, actor=caller.actor))


def handoff(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    ref = ref_of(route.resolve(args["ref"]))
    _take_start()

    spec = HandoffSpec(note=args.get("prompt") or "")
    return _started(lineage.handoff(ref, spec, actor=caller.actor))


def mark(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    ref = ref_of(_own(args.get("ref"), caller))
    after = route.set_user_fields(ref, {"mark": args["state"]}, actor=caller.actor)
    return {"ref": ref, "mark": after.mark.state if after.mark else None}


def rename(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    ref = ref_of(_own(args.get("ref"), caller))
    rates.take("rename", caller.ref or "unknown")
    after = route.set_user_fields(ref, {"name": args["name"]}, actor=caller.actor)
    return {"ref": ref, "name": after.name}


def kill(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    if caller.ref is None:
        raise Refused("not_yours", "you are not a known agent")
    target = ref_of(route.resolve(args["ref"]))
    if target == caller.ref:
        raise Refused("bad_request", "you cannot end yourself")
    rates.take("kill", caller.ref)
    # The machine that owns the record refuses an agent the caller did not start.
    after = route.kill(target, actor=caller.actor)
    return {"ref": target, "state": after.state}


def group(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    op, given = args["op"], dict(args.get("args") or {})
    reserved = [key for key in RESERVED if key in given]
    if reserved:
        raise Refused("bad_request", f"args may not hold {', '.join(reserved)}")
    if op in ("merge", "rm"):
        if not args.get("confirm"):
            raise Refused("confirm_required", f"{op} cannot be undone: pass confirm true")
        if op == "rm":
            given["yes"] = True
    rates.take("group", caller.ref or "unknown")
    registry = groups.apply(op, caller.actor, args.get("expect_rev"), **given)
    return {"rev": registry.rev, "projects_rev": registry.projects_rev}


def cleanup(args: dict[str, Any], caller: Caller) -> dict[str, Any]:
    dry_run = args.get("dry_run", True)
    if not dry_run and not args.get("confirm"):
        raise Refused("confirm_required", "this removes records: pass confirm true")
    dry_run = dry_run or caller.ref is None
    if not dry_run:
        rates.take("sweep", caller.ref or "unknown")
    host = args.get("host")
    done = sweep.sweep(
        actor=caller.actor,
        dry_run=dry_run,
        limit=args.get("limit", 60),
        hosts=[host] if host else None,
        only_spawned_by=caller.ref,
    )
    if gone := [item.ref for item in done.items if item.deleted]:
        lineage.forget(gone)  # they leave their groups and projects at once
    return results.compact(done)
