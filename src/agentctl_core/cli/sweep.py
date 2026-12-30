"""`actl sweep`: delete the records of dead agents, on every machine; a dry run unless --yes."""

from __future__ import annotations

import argparse
from typing import TextIO

from agentctl_core.agents import rails, rates
from agentctl_core.cli import fields, output
from agentctl_core.groups import lineage
from agentctl_core.hosts import sweep


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--yes", action="store_true", help="delete; without it nothing is")
        parser.add_argument(
            "--limit", type=int, default=sweep.LIMIT_DEFAULT, metavar="N", help="at most N"
        )
        parser.add_argument("--host", action="append", help="only this machine (may be repeated)")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        actor = rails.cli_actor()
        own = actor.agent  # None for a person; an agent sweeps only the workers it started
        dry = not args.yes or own == rails.UNKNOWN
        if not dry:
            rates.take_by("sweep", actor)
        result = sweep.sweep(
            actor=actor,
            dry_run=dry,
            limit=args.limit,
            hosts=args.host or None,
            only_spawned_by=own,
        )
        if not dry:
            lineage.forget([item.ref for item in result.items if item.deleted])
        lines = [
            output.clean(f"{i.ref}  {i.name}  {i.dead_since}  {i.why}".rstrip())
            for i in result.items
        ]
        lines += [f"skipped: {host} ({why})" for host, why in result.skipped.items()]
        if not (dry and result.items):
            lines.append(f"deleted {sum(item.deleted for item in result.items)}")
        elif own == rails.UNKNOWN:
            lines.append("nothing deleted: this agent is not known here, so it can only list")
        else:
            lines.append("nothing deleted: run again with --yes to delete these")
        return fields.emit(args, out, result, lines)
