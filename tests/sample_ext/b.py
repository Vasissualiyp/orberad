"""`sample-b`: extends `sample-a`, and adds a card field, a command, a fleet tool and a badge."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, TextIO

from agentctl_core.cli import output
from agentctl_core.kernel.contrib import AssetBundle, CardField, CliCommand, McpTool
from sample_ext.a import Greeting

STATIC = Path(__file__).resolve().parent / "static" / "b"
ECHO_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}

# The service of `sample-a`, known once boot is over.
_services: dict[str, Any] = {}


def echo(args: dict[str, Any], caller: Any) -> dict[str, Any]:
    return {"text": args["text"], "greeting": _services["greeter"].greet("mcp")}


def chars(record: Any) -> dict[str, int]:
    return {"chars": len(record.task)}


class Command:
    """`actl sample-b hello NAME`"""

    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("hello").add_argument("name")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        text = _services["greeter"].greet(args.name)
        if args.json:
            output.emit_json(out, {"text": text})
        else:
            print(text, file=out)
        return 0


class Extension:
    id = "sample-b"
    owner = "sample-b"
    requires = ("sample-a",)

    def register(self, api: Any) -> None:
        def find(booted: Any) -> None:
            _services["greeter"] = booted.services.require("sample-a.greeter", ">=1,<2")

        api.on_ready(find)
        api.points.contribute("sample-a.greetings", Greeting("b", "hello from b"))
        api.points.contribute("core.card_fields", CardField("sample-b", chars))
        command = CliCommand("sample-b", "greet, from the sample extension", "sample_ext.b:Command")
        api.points.contribute("core.cli", command)
        tool = McpTool("sample-b_echo", ECHO_SCHEMA, echo, rails="read")
        api.points.contribute("core.mcp_tools", tool)
        bundle = AssetBundle(self.owner, str(STATIC), entries=("badge.js",), surface="app")
        api.points.contribute("core.assets", bundle)


CONTRIBUTOR = Extension()
