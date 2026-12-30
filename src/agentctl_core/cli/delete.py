"""`actl delete`: remove the records of dead agents, after asking."""

from __future__ import annotations

import argparse
from typing import TextIO

from agentctl_core.agents import rails, records
from agentctl_core.cli import fields
from agentctl_core.cli.fields import opt
from agentctl_core.groups import lineage
from agentctl_core.hosts import route
from agentctl_core.model.types import DeleteResult


def _run(args: argparse.Namespace, out: TextIO) -> int:
    actor = rails.cli_actor()
    if len(args.refs) == 1 and not args.dry_run:
        rec = route.resolve(args.refs[0])
        rails.check(actor, "delete", rec)  # a refused delete asks nothing
        if not args.yes and not fields.confirm(f"Delete {records.card(rec).sid}?"):
            return fields.cancelled(args, "not deleted")
        ref = lineage.delete(f"{rec.host}/{rec.key}", actor=actor)
        return fields.emit(args, out, {"deleted": True}, [f"deleted {ref}"])
    if not (args.dry_run or args.yes or fields.confirm(f"Delete {len(args.refs)} agents?")):
        return fields.cancelled(args, "not deleted")
    results = lineage.delete_dead(args.refs, actor=actor, dry_run=args.dry_run)
    return fields.emit(args, out, {"results": results}, map(_line, results))


def _line(result: DeleteResult) -> str:
    if result.deleted:
        return f"deleted {result.ref}"
    if result.eligible:
        return f"would delete {result.ref}"
    return f"kept {result.ref}: {result.why}"


Command = fields.Command(
    _run,
    opt("refs", nargs="+", metavar="REF"),
    opt("--dry-run", action="store_true", help="only say what would go"),
    opt("--yes", action="store_true", help="do not ask"),
)
