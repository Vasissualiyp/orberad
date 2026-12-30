"""`actl send`: type a message into an agent."""

from __future__ import annotations

import argparse
import sys
from typing import TextIO

from agentctl_core.agents import rails, rates, records
from agentctl_core.agents.send import MAX_TEXT
from agentctl_core.agents.stamp import from_actor
from agentctl_core.cli import output
from agentctl_core.hosts import route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("ref", metavar="REF", help="host/key, key or short id")
        parser.add_argument("text", nargs="+", metavar="TEXT", help='the message; "-" reads stdin')
        parser.add_argument("--no-enter", action="store_true", help="type it without sending")
        parser.add_argument("--force", action="store_true", help="send at a permission prompt")
        parser.add_argument("--expect-since", metavar="TS", help="refuse if the state changed")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        text = _stdin() if args.text == ["-"] else " ".join(args.text)
        actor = rails.cli_actor()
        stamped = from_actor(actor, text)  # a hop too many is refused before anything is asked
        target = route.resolve(args.ref)
        ref = ids.ref(target.host, target.key)
        rates.take_message(actor, ref)
        rec = route.send(
            ref,
            stamped,
            actor=actor,
            expect_since=args.expect_since,
            enter=not args.no_enter,
            force=args.force,
        )
        card = records.card(rec)
        if args.json:
            output.emit_json(out, {"sent": True, "card": card})
        else:
            print(f"sent to {card.sid}", file=out)
        return output.EXIT_OK


def _stdin() -> str:
    try:
        # One past the limit, so that an endless input is refused instead of read.
        return sys.stdin.read(MAX_TEXT + 1)
    except UnicodeDecodeError:
        raise Refused("bad_request", "the input is not text") from None
