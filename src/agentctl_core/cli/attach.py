"""`actl attach`: open an agent's terminal."""

from __future__ import annotations

import argparse
import os
import shlex
from typing import TextIO

from agentctl_core import agents
from agentctl_core.cli import fields
from agentctl_core.cli.fields import REF, opt
from agentctl_core.kernel.errors import ActlError


def _run(args: argparse.Namespace, out: TextIO) -> int:
    argv = agents.attach_command(args.ref, here=args.here)
    if args.json or args.print:  # one JSON object, or the command: nothing is run
        return fields.emit(args, out, {"argv": argv}, [shlex.join(argv)])
    try:
        os.execvpe(argv[0], argv, os.environ)  # noqa: S606 - an argv, never a shell
    except OSError as error:
        raise ActlError(f"cannot run {argv[0]}: {error.strerror}") from None
    return 0


Command = fields.Command(
    _run,
    REF,
    opt("--here", action="store_true", help="in this terminal"),
    opt("--print", action="store_true", help="show the command, run nothing"),
)
