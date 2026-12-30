"""`orberad good hello NAME`: one line for every greeting in `good.greetings`."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, TextIO

from orberad.kernel.contrib import CliCommand


@dataclass(frozen=True)
class Greeting:
    id: str
    text: str


class Command:
    greetings: tuple[Greeting, ...] = ()  # set once every plugin is registered

    def configure(self, parser: argparse.ArgumentParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("hello", help="greet someone").add_argument("name")

    def run(self, args: argparse.Namespace, out: TextIO) -> int:
        for greeting in self.greetings:
            print(f"{greeting.text}, {args.name}", file=out)
        try:
            from demo_wheel import WORD  # there once [python] asks for demo-wheel
        except ImportError:
            return 0
        print(f"the wheel says {WORD}", file=out)
        return 0


COMMAND = Command()


class Plugin:
    id = owner = "good"

    def register(self, api: Any) -> None:
        api.points.define("good.greetings", Greeting, key="id")
        api.points.contribute("good.greetings", Greeting("good", "hello from good"))
        api.points.contribute(
            "core.cli", CliCommand("good", "greet", "orberad_good.plugin:COMMAND")
        )

        def ready(booted: Any) -> None:
            COMMAND.greetings = tuple(booted.points.items("good.greetings"))

        api.on_ready(ready)
