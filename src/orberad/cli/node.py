"""`orberad node`: help only. `entry.py` answers `orberad node call OP` before the command line."""

from __future__ import annotations

import argparse
from typing import TextIO

from orberad.cli import output
from orberad.hosts import node

TEXT = (
    "The other side of a machine reached over ssh: another orberad runs `orberad node call OP` "
    "there and "
    "writes one JSON request on stdin; the answer is one line starting with ORBERAD-NODE. Not for "
    "people; see docs/hosts.md."
)


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.description = TEXT
        actions = parser.add_subparsers(dest="action", parser_class=type(parser))
        ops = "one of: " + ", ".join(node.ops())
        call = actions.add_parser("call", help=f"answer one request; OP is {ops}")
        call.add_argument("op", metavar="OP", help=ops)

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        print(TEXT, file=out)
        return output.EXIT_USAGE
