"""`actl kill`: end an agent, after asking."""

from __future__ import annotations

import argparse
from typing import TextIO

from agentctl_core.agents import rails, rates, records
from agentctl_core.cli import fields, output
from agentctl_core.hosts import route
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("ref", metavar="REF", help="host/key, key or short id")
        parser.add_argument("--yes", action="store_true", help="do not ask")
        parser.add_argument("--expect-since", metavar="TS", help="refuse if the state changed")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        actor = rails.cli_actor()
        rec = route.resolve(args.ref)
        if not args.yes and not _confirmed(rec, actor, args.expect_since):
            return fields.cancelled(args, "not killed")
        ref = ids.ref(rec.host, rec.key)
        rates.take_by("kill", actor)
        card = records.card(route.kill(ref, actor=actor, expect_since=args.expect_since))
        if args.json:
            output.emit_json(out, {"killed": True, "card": card})
        else:
            print(f"killed {card.sid}", file=out)
        return output.EXIT_OK


def _confirmed(rec: Agent, actor: Actor, expect_since: str | None) -> bool:
    """Ask on the terminal. The rails come first: a refused kill asks nothing."""
    rails.check(actor, "kill", rec, expect_since)
    card = records.card(rec)
    return fields.confirm(f'Kill {card.sid} "{output.clean(card.title)}"?')
