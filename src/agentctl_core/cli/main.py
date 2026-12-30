"""The `actl` command line, built from the commands of `core.cli`.

A command's target has `configure(parser)` and `run(args, out) -> int`. Its module is imported
only when the command is chosen. `args` holds what `configure` declared, plus `json` (--json was
given) and `booted` (the registry of this process).
"""

from __future__ import annotations

import argparse
import functools
import os
import sys
from collections.abc import Mapping, Sequence
from typing import Any, TextIO

from agentctl_core.cli import output
from agentctl_core.kernel import lazy
from agentctl_core.kernel.boot import Booted
from agentctl_core.kernel.contrib import CliCommand

JSON_FLAG = "--json"
HOOK_SETUP = ("install", "uninstall", "status")


class _Usage(Exception):
    pass


class _Exit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class Parser(argparse.ArgumentParser):
    """argparse that raises instead of ending the process, and prints help where told."""

    def __init__(self, *args: Any, out: TextIO | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)
        self.out = out

    def print_help(self, file: Any = None) -> None:
        super().print_help(file or self.out)

    def error(self, message: str) -> None:
        command = self.prog.removeprefix("actl").strip()
        raise _Usage(f"{command}: {message}" if command else message)

    def exit(self, status: int = 0, message: str | None = None) -> None:
        if message:
            print(message, end="", file=self.out or sys.stdout)
        raise _Exit(status)


class HookCommand:
    """`hook` in the help list; entry.py runs the hook itself, before anything boots. Only
    `hook install|uninstall|status` comes through here."""

    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("kind")
        parser.add_argument("event", nargs="?")
        parser.add_argument("--global", dest="global_", action="store_true")
        parser.add_argument("--kind", dest="harness", default="claude", help="with install")
        parser.add_argument("--yes", action="store_true")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.kind in HOOK_SETUP:
            if args.kind != "status":
                _refuse_agents(f"hook {args.kind}")
            return lazy.lazy("agentctl_core.cli.hookinstall:run")(args, out)
        if args.event is None:
            raise _Usage("hook: an event is required")
        argv = [args.kind, args.event, *(["--global"] if args.global_ else [])]
        return lazy.lazy("agentctl_core.hook:main")(argv)


def split_json(argv: Sequence[str]) -> tuple[list[str], bool]:
    """(argv without --json, whether it was there). After "--" everything is text."""
    args = list(argv)
    end = args.index("--") if "--" in args else len(args)
    head = [a for a in args[:end] if a != JSON_FLAG]
    return head + args[end:], len(head) != end


def load(item: CliCommand) -> Any:
    target = lazy.resolve(item.target)
    return target() if isinstance(target, type) else target


def build_parser(
    commands: Mapping[str, CliCommand], chosen: str | None, out: TextIO | None = None
) -> tuple[Parser, Any]:
    """The parser with every command listed and only `chosen` configured; and its target."""
    parser = Parser(
        prog="actl",
        description="Control coding agents.",
        epilog=output.EXIT_CODES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        out=out,
    )
    parser.add_argument(JSON_FLAG, action="store_true", help="print one JSON object")
    parser.add_argument("--version", action="store_true", help="version, licence and source")
    # entry.py acts on it before anything boots; here so that the help names it.
    parser.add_argument("--safe", action="store_true", help="start without any plugin")
    subparsers = parser.add_subparsers(
        metavar="COMMAND", dest="_command", parser_class=functools.partial(Parser, out=out)
    )
    target = None
    for name, item in commands.items():
        sub = subparsers.add_parser(name, help=item.help, description=item.help)
        if name == chosen:
            target = load(item)
            target.configure(sub)
    return parser, target


def run(
    argv: Sequence[str], booted: Booted, out: TextIO | None = None, err: TextIO | None = None
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args, as_json = split_json(argv)
    try:
        status = _dispatch(args, booted, out, as_json=as_json)
        out.flush()
        return status
    except _Usage as error:
        output.error_line(err, str(error), "bad_request", as_json=as_json)
        return output.EXIT_USAGE
    except _Exit as done:
        return done.status
    except SystemExit as done:  # a command of a plugin may use it
        return done.code if isinstance(done.code, int) else int(done.code is not None)
    except KeyboardInterrupt:
        print(file=err)
        return output.EXIT_INTERRUPTED
    except BrokenPipeError:
        _discard(out)
        return output.EXIT_ERROR
    except Exception as error:
        return output.report(err, error, as_json=as_json)


def _dispatch(args: list[str], booted: Booted, out: TextIO, *, as_json: bool) -> int:
    commands = {item.name: item for item in booted.points.items("core.cli")}
    chosen = next((a for a in args if not a.startswith("-")), None)
    parser, target = build_parser(commands, chosen, out)
    if not args:
        parser.print_help()
        return output.EXIT_USAGE
    namespace = parser.parse_args(args)
    if namespace._command is None:
        raise _Usage("a command is required (see actl --help)")
    if commands[namespace._command].inside_agent == "refuse":
        _refuse_agents(namespace._command)
    namespace.json = as_json
    namespace.booted = booted
    return target.run(namespace, out) or output.EXIT_OK


def _refuse_agents(command: str) -> None:
    from agentctl_core.agents import rails
    from agentctl_core.kernel.errors import Refused

    if rails.cli_actor().agent is not None:
        raise Refused("inside_agent", f"an agent cannot run `actl {command}`; ask the person")


def _discard(out: TextIO) -> None:
    """The reader went away: keep the interpreter from failing again while it closes."""
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, out.fileno())
    except (OSError, ValueError):
        pass
