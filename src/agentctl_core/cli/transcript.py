"""`actl transcript` and `actl brief`: what an agent said and is doing."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from typing import TextIO

from agentctl_core import agents
from agentctl_core.agents import rails
from agentctl_core.cli import fields
from agentctl_core.cli.fields import REF, opt
from agentctl_core.harness import registry
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Brief as AgentBrief
from agentctl_core.model.types import TurnPage


def _transcript(args: argparse.Namespace, out: TextIO) -> int:
    if not (args.tool or args.around):  # those two read this machine's agents only
        where = {"since": args.since, "before": args.before, "limit": args.n}
        page = route.transcript(args.ref, actor=rails.cli_actor(), **where)
        return fields.emit(args, out, page, _turns(page))
    rec = agents.get(args.ref)
    rails.check(rails.cli_actor(), "read", rec)
    harness = registry.get(rec.kind)
    for option, cap in (("tool", "tool_output"), ("around", "around")):
        if getattr(args, option) and cap not in harness.caps:
            raise Refused("unsupported", f"{harness.label} has no --{option}")
    if args.tool:
        tool = harness.tool_output(rec, args.tool)
        return fields.emit(args, out, tool, [tool["text"]])
    more = {"around": args.around} if args.around else {}
    page = harness.transcript(rec, args.since, args.n, before=args.before, **more)
    return fields.emit(args, out, page, _turns(page))


def _turns(page: TurnPage) -> Iterator[str]:
    for turn in page.turns:
        marker = f"[{turn.marker}]" if turn.marker else ""
        yield "  ".join(filter(None, (turn.role, turn.ts, marker)))
        yield from filter(None, [turn.text])
        yield from (f"  > {tool.summary or tool.name}" for tool in turn.tools)
        yield ""


def _brief(args: argparse.Namespace, out: TextIO) -> int:
    rec = agents.get(args.ref)
    rails.check(rails.cli_actor(), "read", rec)
    brief = agents.brief(rec)
    return fields.emit(args, out, brief, _summary(brief))


def _summary(brief: AgentBrief) -> Iterator[str]:
    yield f"{brief.ref}  {brief.word}  since {brief.since}"
    blocked = (brief.blocked_on or {}).get("text")
    rows = (("task", brief.task), ("asked", brief.last_prompt), ("now", brief.now))
    yield from (f"{name}: {value}" for name, value in (*rows, ("blocked on", blocked)) if value)
    yield from (f"file: {row.get('path')}" for row in brief.files_touched)


Transcript = fields.Command(
    _transcript,
    REF,
    opt("--since", metavar="CURSOR", help="what followed this cursor"),
    opt("--before", metavar="CURSOR", help="what came before it"),
    opt("-n", type=int, default=40, help="turns"),
    opt("--around", metavar="ID", help="the turns around this one"),
    opt("--tool", metavar="REF", help="the full output of one tool call"),
)
Brief = fields.Command(_brief, REF)
