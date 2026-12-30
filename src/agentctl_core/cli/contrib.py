"""The built-in commands. Each command's module is imported only when that command is chosen."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import CliCommand

# name, help line
COMMANDS = (
    ("new", "start an agent"),
    ("ls", "list the agents"),
    ("send", "send a message to an agent"),
    ("peek", "show an agent's terminal"),
    ("kill", "end an agent"),
    ("hook", "the entry point that harnesses call (not for people)"),
    ("doctor", "check this installation"),
    ("answer", "answer a permission prompt or a question"),
    ("continue", "continue the agents whose limit has ended"),
    ("wait", "wait until agents stop working"),
    ("run", "run a prompt in a new agent and print the reply"),
    ("attach", "open an agent's terminal"),
    ("mark", "mark an agent done, idle or working"),
    ("unmark", "remove the mark"),
    ("seen", "note that you have seen an agent"),
    ("pin", "pin an agent"),
    ("label", "label an agent"),
    ("name", "name an agent"),
    ("dismiss", "hide an agent until its state changes"),
    ("undismiss", "show a dismissed agent again"),
    ("model", "switch an agent's model"),
    ("models", "list the models"),
    ("delete", "delete dead agents"),
    ("revive", "resume dead agents"),
    ("handoff", "hand an agent's work to a new agent"),
    ("duplicate", "start an agent like another one"),
    ("transcript", "show an agent's conversation"),
    ("brief", "summarise what an agent is doing"),
    ("search", "search the agents' conversations"),
    ("grep", "search past conversations"),
    ("recent", "list past sessions"),
    ("put", "send files to an agent"),
    ("uploads", "list or remove the files sent to an agent"),
    ("outbox", "files an agent published"),
    ("symbols", "what the state words and signs mean"),
    ("hosts", "list, check and set up the other machines"),
    ("group", "groups and projects: list, show and change them"),
    ("sweep", "delete dead agents' records (a dry run unless --yes)"),
    ("node", "the other side of a machine reached over ssh (not for people)"),
)
# commands that share a module; any other is `agentctl_core.cli.<name>:Command`
TARGETS = {
    "hook": "main:HookCommand",  # `actl hook KIND EVENT` never reaches it: it boots nothing
    "continue": "lifecycle:Continue",
    "wait": "lifecycle:Wait",
    "run": "lifecycle:Run",
    **{n: f"fields:{n.title()}" for n in ("mark", "unmark", "seen", "pin", "label", "name")},
    "dismiss": "fields:Dismiss",
    "undismiss": "fields:Undismiss",
    "model": "models:Model",
    "models": "models:Models",
    "handoff": "handoff:Handoff",
    "duplicate": "handoff:Duplicate",
    "transcript": "transcript:Transcript",
    "brief": "transcript:Brief",
    **{n: f"sessions:{n.title()}" for n in ("search", "grep", "recent")},
    "put": "files:Put",
    "uploads": "files:Uploads",
    "outbox": "files:Outbox",
}
REFUSED_INSIDE_AGENTS = ("answer", "handoff", "revive")


class Commands:
    id = "core.cli"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        for name, text in COMMANDS:
            target = "agentctl_core.cli." + TARGETS.get(name, f"{name}:Command")
            inside = "refuse" if name in REFUSED_INSIDE_AGENTS else "allow"
            command = CliCommand(name, text, target, inside_agent=inside)
            api.points.contribute("core.cli", command)
