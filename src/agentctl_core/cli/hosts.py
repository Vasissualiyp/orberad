"""`actl hosts`: the other machines, whether they answer, and setting one up."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import TextIO

from agentctl_core.cli import fields, ls, output
from agentctl_core.hosts import fleet, inventory, node, setup
from agentctl_core.kernel.errors import Refused

FRESH_HELP = "ask every machine again"


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--fresh", action="store_true", help=FRESH_HELP)
        actions = parser.add_subparsers(dest="action", parser_class=type(parser))
        listing = actions.add_parser("ls", help="list the machines (the default)")
        # without a default of its own, it keeps a --fresh that was written before "ls"
        listing.add_argument(
            "--fresh", action="store_true", default=argparse.SUPPRESS, help=FRESH_HELP
        )
        check = actions.add_parser("check", help="ask a machine whether actl answers there")
        check.add_argument("host", metavar="HOST")
        install = actions.add_parser("setup", help="install the node program on a machine")
        install.add_argument("host", metavar="HOST")
        install.add_argument("--yes", action="store_true", help="do not ask")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.action == "check":
            return _check(args, out)
        if args.action == "setup":
            return _setup(args, out)
        return _list(args, out)


def _list(args: argparse.Namespace, out: TextIO) -> int:
    if args.fresh:
        ls.retry_down()
    max_age = 0.0 if args.fresh else None
    hosts = fleet.snapshot(all=True, max_age=max_age, wait=ls.wait_s()).hosts
    table = [("HOST", "STATUS", "AGE", "AGENTS", "VERSION")]
    for host in hosts:
        age = "" if host.age_s is None else ls.age_text(host.age_s)
        agents = str(sum(host.counts.values()))
        version = output.clean(host.version or "")
        table.append((host.name, str(host.x.get("status", "")), age, agents, version))
    lines = ls.columns(table)
    shown = [lines[0]]
    for host, line in zip(hosts, lines[1:], strict=True):
        shown.append(line)
        if not host.up and host.error:
            shown.append(f"    {output.clean(host.error)}")  # one line, whatever it says
    return fields.emit(args, out, {"hosts": hosts}, shown)


def _check(args: argparse.Namespace, out: TextIO) -> int:
    conf = inventory.get(args.host)
    if conf.local:
        raise Refused("bad_request", "this is this machine")
    fleet.touch(conf.name)
    try:
        info = node.call(conf.name, "info", {}, timeout=conf.timeout)
        fleet.misnamed(conf.name, info.get("host"))
    except Refused as error:
        if error.code != "host_down":
            raise
        status = error.extra.get("status")
        raise Refused(error.code, f"{error} (status: {status})", **error.extra) from None
    tmux = "yes" if info.get("tmux") else "no"
    line = (
        f"{conf.name}: ok, actl {info.get('version')}, Python {info.get('python')}, "
        f"protocol {info.get('protocol')}, tmux {tmux}"
    )
    data = {"host": conf.name, "ok": True, "info": info}
    return fields.emit(args, out, data, [output.clean(line)])  # the other machine wrote parts


def _setup(args: argparse.Namespace, out: TextIO) -> int:
    with tempfile.TemporaryDirectory() as work:
        plan = setup.plan(args.host, work=Path(work))
        size = (Path(plan.archive).stat().st_size + 1023) // 1024
        print(
            f"This installs the node program on {plan.host} ({size} KB) and runs:", file=sys.stderr
        )
        for command in plan.commands:
            print(f"  {output.clean(command)}", file=sys.stderr)
        if not (args.yes or fields.confirm(f"Go on with {plan.host}?")):
            return fields.cancelled(args, "not installed")
        fleet.touch(plan.host)
        answer = setup.run(plan, yes=True)
    line = (
        f"{plan.host}: node {answer['version']} installed at {answer['path']} "
        f"(Python {answer['python']})"
    )
    return fields.emit(args, out, answer, [line])
