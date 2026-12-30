"""`actl mcp`. entry.py normally takes it before the command line boots everything."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TextIO

from agentctl_core.mcp import server


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        pass  # no options: the client talks over stdin and stdout

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        """Only the protocol may reach stdout: what tools, plugins or the programs they run print
        goes to stderr instead."""
        sys.stdout.flush()
        protocol = os.fdopen(os.dup(1), "wb")
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        return server.main(sys.stdin.buffer, protocol)
