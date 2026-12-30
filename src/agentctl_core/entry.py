"""The `actl` program: boot every contributor, then hand over to the command line."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO

from agentctl_core import builtin
from agentctl_core.harness import registry
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.errors import ActlError, ConfigError
from agentctl_core.kernel.paths import Paths


def main(argv: Sequence[str] | None = None) -> int:
    args = _safe_flag(list(sys.argv[1:] if argv is None else argv))
    # The hook entry and the version never boot: a broken config or plugin cannot stop them.
    if args[:1] == ["hook"] and args[1:2] not in (["install"], ["uninstall"], ["status"]):
        from agentctl_core import hook

        return hook.main(args[1:])
    wants_help = "-h" in args or "--help" in args
    if (args[:2] == ["node", "call"] or args[:1] == ["mcp"]) and not wants_help:
        return _light(args)
    if "--version" in args and set(args) <= {"--version", "--json"}:
        from agentctl_core.cli import version

        return version.run(as_json="--json" in args)
    if args[:2] == ["plugin", "_trial"]:
        return _trial(args[2:])
    try:
        booted = _boot(plugins=_loads_plugins(args))
    except ActlError as error:
        return _fail(error, as_json="--json" in args)
    from agentctl_core.cli.main import run

    return run(args, booted)


def _loads_plugins(args: list[str]) -> bool:
    """Not for `actl plugin`, so that a broken plugin can always be switched off; not for
    `web serve`: the server boots them itself, after it wrote the marker by which a plugin that
    ends or hangs the process is left out next time; not for `web restart`, whose trial boot
    names a plugin that would end or hang it. No option before these words takes a value."""
    words = [a for a in args if not a.startswith("-")]
    return words[:1] != ["plugin"] and words[:2] not in (["web", "serve"], ["web", "restart"])


def _safe_flag(args: list[str]) -> list[str]:
    """Take `--safe` from the flags before the command; it means ACTL_SAFE=1, children included."""
    first = next((n for n, a in enumerate(args) if not a.startswith("-")), len(args))
    if "--safe" not in args[:first]:
        return args
    os.environ["ACTL_SAFE"] = "1"
    return [a for a in args[:first] if a != "--safe"] + args[first:]


def _light(args: list[str]) -> int:
    """`node call OP` and `mcp`: a light boot, and stdout kept for their one protocol: what else
    is printed, also by the programs they run, goes to stderr."""
    out = _keep_stdout()
    with contextlib.redirect_stdout(sys.stderr):
        try:
            paths = Paths.from_env()
            settings = config.load(paths)
            booted = boot(
                builtin.light_contributors(config=settings, env=os.environ),
                paths=paths,
                config=settings,
                surface="cli",
                disabled=builtin.disabled_owners(settings),
            )
        except ActlError as error:
            if args[0] == "node":
                from agentctl_core.hosts import node

                return node.fail(error, out)
            return _fail(error, as_json=True)
        registry.install(booted.points.items("core.harnesses"))
        _install_launch_settings(booted)
        if args[0] == "node":
            from agentctl_core.hosts import node

            return node.serve(args[2:], sys.stdin.buffer, out)
        from agentctl_core.mcp import server

        return server.main(sys.stdin.buffer, out)


def _keep_stdout() -> BinaryIO:
    """A private copy of stdout for the answer; descriptor 1 goes to stderr from here on."""
    sys.stdout.flush()
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    return out


def _trial(argv: list[str]) -> int:
    """`actl plugin _trial [--lock FILE] [--path DIR] --json`, the child of plugins/trial.py:
    boot as the commands and the light surfaces would, start nothing, print both reports."""
    parser = argparse.ArgumentParser(prog="actl plugin _trial", allow_abbrev=False)
    parser.add_argument("--lock", type=Path)
    parser.add_argument("--path")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    out = _keep_stdout()
    from agentctl_core.plugins import loader

    def loading(plugin_id: str) -> None:  # names the culprit of a hang or of a dead process
        out.write(b"\n" + json.dumps({"loading": plugin_id}).encode() + b"\n")
        out.flush()

    loader.progress = loading
    with contextlib.redirect_stdout(sys.stderr):
        try:
            answer = _trial_reports(args.lock, args.path)
        except ActlError as error:
            answer = {"ok": False, "reason": str(error), "report": [], "light": []}
    # The newline first: what a plugin printed without one must not join the answer.
    out.write(b"\n" + json.dumps(answer).encode() + b"\n")
    out.flush()
    return 0


def _trial_reports(lock: Path | None, path: str | None) -> dict:
    paths = Paths.from_env()
    settings = config.load(paths)
    if path:
        trees = [*settings.get("plugins.paths", []), path]
        data = config.merge(dict(settings), {"plugins": {"paths": trees}})
        settings = config.Config(data, settings.files)
    answer = {}
    for name in ("report", "light"):
        if name == "report":
            found = builtin.contributors(config=settings, env=os.environ, lock_path=lock)
        else:
            found = builtin.light_contributors(config=settings, env=os.environ, lock_path=lock)
        booted = boot(
            found,
            paths=paths,
            config=settings,
            surface="cli",
            disabled=builtin.disabled_owners(settings),
        )
        answer[name] = [dataclasses.asdict(entry) for entry in booted.report]
    return answer


def _boot(*, plugins: bool) -> Booted:
    from agentctl_core.agents.attach import install_openers  # not on the hook's fast path

    paths = Paths.from_env()
    settings = config.load(paths)
    booted = boot(
        builtin.contributors(config=settings, env=os.environ, plugins=plugins),
        paths=paths,
        config=settings,
        surface="cli",
        disabled=builtin.disabled_owners(settings),
    )
    registry.install(booted.points.items("core.harnesses"))
    _install_launch_settings(booted)
    install_openers(booted.points.items("core.attach_openers"))
    return booted


def _install_launch_settings(booted: Booted) -> None:
    from agentctl_core.agents import launchsettings

    launchsettings.install_from(booted.points)


def _fail(error: ActlError, *, as_json: bool) -> int:
    body = {"error": str(error), "code": error.code}
    line = json.dumps(body) if as_json else f"actl: {error}"
    print(line, file=sys.stderr)
    return 2 if isinstance(error, ConfigError) else 1
