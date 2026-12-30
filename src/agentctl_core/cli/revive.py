"""`actl revive`: bring back the agents that died with their tmux server."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from typing import TextIO

from agentctl_core import agents
from agentctl_core.agents import rails, records
from agentctl_core.agents.results import BootResult
from agentctl_core.cli import fields, output
from agentctl_core.cli.fields import opt
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.model.types import Actor


def _run(args: argparse.Namespace, out: TextIO) -> int:
    actor = rails.cli_actor()
    # --yes is accepted with them, as kill and delete accept it: they ask nothing anyway
    if (args.ref or args.discard) and (args.dry_run or (args.ref and args.discard)):
        raise Refused("bad_request", "REF and --discard take no other option but --yes")
    if args.ref:
        rec = route.revive(args.ref, actor=actor)
        return fields.emit_card(args, out, rec, "revived")
    if args.discard:
        from agentctl_core.agents.revive import discard

        count = discard()
        return fields.emit(args, out, {"discarded": count}, [f"discarded {count}"])
    if args.yes:
        result = agents.revive_boot(actor=actor, dry_run=args.dry_run)
        return fields.emit(args, out, result, _lines(result))
    return _ask(args, out, actor)


def _ask(args: argparse.Namespace, out: TextIO, actor: Actor) -> int:
    pending = agents.revive_pending()
    cards = tuple(records.card(rec) for rec in pending)
    if args.dry_run or not pending:
        result = BootResult(pending=len(pending), would_start=cards)
        return fields.emit(args, out, result, _lines(result))
    for card in cards:
        print(output.clean(f"  {card.sid}  {card.title}"), file=sys.stderr)
    if not fields.confirm(f"Revive {len(pending)} agents?"):
        return fields.cancelled(args, "not revived")
    started, failed = [], []
    for rec, card in zip(pending, cards, strict=True):
        try:
            revived = agents.revive(rec, actor=actor)
            started.append(records.card(revived))
        except ActlError as error:  # one that cannot start does not stop the others
            failed.append({"ref": card.ref, "why": str(error)})
    result = BootResult(tuple(started), tuple(failed))
    return fields.emit(args, out, result, _lines(result))


def _lines(result: BootResult) -> Iterator[str]:
    yield from (f"revived {card.sid}" for card in result.started)
    yield from (f"would revive {card.sid}  {card.title}" for card in result.would_start)
    yield from (f"failed {row['ref']}: {row['why']}" for row in result.failed)
    if result.skipped:
        yield f"nothing done: {result.skipped}"
    elif result.pending and not result.would_start:
        yield f"{result.pending} still pending"
    elif not (result.started or result.failed or result.would_start):
        yield "nothing to revive"


Command = fields.Command(
    _run,
    opt("ref", nargs="?", metavar="REF", help="one agent (default: all)"),
    opt("--dry-run", action="store_true", help="only say what would start"),
    opt("--yes", action="store_true", help="unattended, once per boot"),
    opt("--discard", action="store_true", help="forget the pending ones"),
)
