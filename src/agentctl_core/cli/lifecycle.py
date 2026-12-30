"""`actl continue|wait|run`."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TextIO

from agentctl_core import agents
from agentctl_core.agents import rails
from agentctl_core.agents.lifecycle import DONE_STATES
from agentctl_core.cli import fields, output
from agentctl_core.cli.fields import opt
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import expand_user
from agentctl_core.model.types import WORDS, StartSpec


def _failed(args: argparse.Namespace, message: str, code: str) -> int:
    output.error_line(sys.stderr, message, code, as_json=args.json)
    return output.EXIT_ERROR


def _continue(args: argparse.Namespace, out: TextIO) -> int:
    refs = agents.continue_(kind=args.kind, actor=rails.cli_actor())
    lines = [f"continued {ref}" for ref in refs] or ["nothing to continue"]
    return fields.emit(args, out, {"continued": refs}, lines)


def _wait(args: argparse.Namespace, out: TextIO) -> int:
    states = tuple(args.state.split(",")) if args.state else DONE_STATES
    if unknown := [state for state in states if state not in WORDS]:
        raise Refused("bad_request", f"no such state: {', '.join(unknown)}")
    result = agents.wait(args.refs, states=states, timeout=args.timeout, any_=args.any)
    lines = [f"finished {card.sid}  {card.word}" for card in result.done]
    lines += [f"waiting for {card.sid}  {card.word}" for card in result.pending]
    fields.emit(args, out, result, lines)
    if not result.timed_out:
        return output.EXIT_OK
    late = ", ".join(card.sid for card in result.pending)
    return _failed(args, f"timed out: {late}", "timeout")


def _go(args: argparse.Namespace, out: TextIO) -> int:
    spec = StartSpec(
        kind=args.kind or args.booted.config.get("agents.default_kind", "claude"),
        cwd=os.path.abspath(expand_user(args.dir)),
        actor=rails.cli_actor(),
        prompt=args.prompt,
        model=args.model,
    )
    path = os.path.abspath(expand_user(args.out)) if args.out else None
    result = agents.run(spec, timeout=args.timeout, out=path, force=args.force, kill=args.kill)
    fields.emit(args, out, result, [result.text] if result.text else [])
    if result.state in ("done", "idle") and not result.timed_out:
        return output.EXIT_OK
    attention = f": {result.card.attention}" if result.card.attention else ""
    message = f"{result.card.sid} is {result.state}{attention}"
    return _failed(args, message, "timeout" if result.timed_out else "not_done")


Continue = fields.Command(_continue, opt("--kind", metavar="K", help="only this harness"))
Wait = fields.Command(
    _wait,
    opt("refs", nargs="+", metavar="REF"),
    opt("--timeout", type=float, default=600.0, metavar="S"),
    opt("--any", action="store_true", help="one of them is enough"),
    opt("--state", metavar="S,...", help="the states to wait for"),
)
Run = fields.Command(
    _go,
    opt("-k", "--kind", help="harness (default: [agents] default_kind)"),
    opt("-C", "--dir", default=".", help="working directory (default: here)"),
    opt("--model"),
    opt("--timeout", type=float, default=1800.0, metavar="S"),
    opt("-o", "--out", metavar="FILE", help="also write the reply there"),
    opt("--force", action="store_true", help="overwrite FILE"),
    opt("--kill", action="store_true", help="end the agent afterwards"),
    opt("prompt", metavar="PROMPT"),
)
