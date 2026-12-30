"""`actl new`: start an agent."""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import replace
from typing import TextIO

from agentctl_core import groups
from agentctl_core.agents import rails, records
from agentctl_core.cli import group, ls, output
from agentctl_core.hosts import inventory
from agentctl_core.kernel.paths import expand_user
from agentctl_core.model.types import StartSpec

FALLBACK_KIND = "claude"


SLUG = re.compile(r"[a-z0-9][a-z0-9_.-]{0,39}")
REF_VALUE = re.compile(r"[A-Za-z0-9_./:-]{1,200}")
REFS_MAX = 8


def _origin(value: str) -> str:
    if not SLUG.fullmatch(value):
        raise argparse.ArgumentTypeError("an origin is a slug: a-z, 0-9, _ . -, at most 40")
    return value


def _ref(value: str) -> tuple[str, str]:
    space, _, ident = value.partition("=")
    if not SLUG.fullmatch(space) or not REF_VALUE.fullmatch(ident):
        raise argparse.ArgumentTypeError("a ref is NS=ID: a slug, then [A-Za-z0-9_./:-]{1,200}")
    return space, ident


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("-k", "--kind", help="harness (default: [agents] default_kind)")
        parser.add_argument("-C", "--dir", help="working directory (default: here, or ~ elsewhere)")
        parser.add_argument("--host", help="start it on this machine")
        parser.add_argument("--group", help="put it into this group")
        parser.add_argument("--join-project", metavar="PROJECT", help="put it into this project")
        parser.add_argument("--model", help="model, as the harness names it")
        parser.add_argument("--name", help="a short name for the agent")
        parser.add_argument("--session", help="tmux session on the program's own server")
        parser.add_argument(
            "--worktree",
            nargs="?",
            const="",
            metavar="NAME",
            help="in a new git worktree beside the repository (default name: the agent's)",
        )
        parser.add_argument(
            "--origin",
            type=_origin,
            default="user",
            help="why it exists: a slug, such as a plugin id",
        )
        parser.add_argument(
            "--ref",
            type=_ref,
            action="append",
            default=[],
            metavar="NS=ID",
            help="a reference kept on the record (repeatable)",
        )
        parser.add_argument("prompt", nargs="?", metavar="PROMPT", help="first message")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if len(args.ref) > REFS_MAX:
            print(f"at most {REFS_MAX} refs", file=sys.stderr)
            return output.EXIT_USAGE
        kind = args.kind or args.booted.config.get("agents.default_kind", FALLBACK_KIND)
        if args.host is not None and args.host != inventory.own():
            cwd = args.dir or "~"  # a directory of that machine: nothing here may resolve it
        else:
            cwd = os.path.abspath(expand_user(args.dir or "."))
        group_id = None
        if args.group is not None:
            group_id = group.group_id(groups.view(), args.group)
        spec = StartSpec(
            kind=kind,
            cwd=cwd,
            actor=rails.cli_actor(),
            prompt=args.prompt,
            model=args.model,
            name=args.name,
            tmux_session=args.session,
            worktree=args.worktree,
            host=args.host,
            group=group_id,
            join_project=args.join_project,
            origin=args.origin,
            refs=dict(args.ref),
        )
        result = groups.start(spec)
        card = replace(records.card(result.agent), group_id=result.group, project_id=result.project)
        if result.join_error:
            text = output.clean(str(result.join_error.get("text")))
            print(f"started, but not joined: {text}", file=sys.stderr)
        if args.json:
            output.emit_json(out, {"card": card, "join_error": result.join_error})
        else:
            sid, name, word, title, place, _ = ls.row(card)
            print("  ".join(filter(None, (sid, name, word, title, place))), file=out)
            print(f"see it with: actl peek {sid}", file=out)
        return output.EXIT_OK
