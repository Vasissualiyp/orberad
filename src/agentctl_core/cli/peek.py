"""`actl peek`: what an agent's terminal shows."""

from __future__ import annotations

import argparse
from typing import TextIO

from agentctl_core.agents import rails
from agentctl_core.cli import output
from agentctl_core.hosts import route


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("ref", metavar="REF", help="host/key, key or short id")
        parser.add_argument("-n", "--lines", type=int, default=200, help="lines of history")
        parser.add_argument("--ansi", action="store_true", help="keep the colours")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        pane = route.peek(args.ref, actor=rails.cli_actor(), lines=args.lines, ansi=args.ansi)
        if args.json:
            output.emit_json(out, pane)
        else:
            # With --ansi the colours asked for are escape sequences: nothing is removed.
            text = pane.text if args.ansi else output.clean(pane.text, lines=True)
            print(text, file=out)
        return output.EXIT_OK
