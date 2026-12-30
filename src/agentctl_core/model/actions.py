"""What is asked of an agent, by whom, and how it is started."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentctl_core.kernel.types import Actor

__all__ = [
    "Actor",
    "Answer",
    "Launch",
    "LaunchSpec",
    "StartSpec",
]


@dataclass(frozen=True)
class Answer:
    """A person's reply to a permission prompt (choice) or a question (parts)."""

    choice: str | None = None  # option number as displayed
    label: str = ""  # its label exactly as displayed, whitespace collapsed
    # [{"key": "q0", "values": ["label"], "text": "free text"}]
    parts: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class StartSpec:
    kind: str
    cwd: str  # absolute or "~/..." on the target host
    actor: Actor
    prompt: str | None = None  # first message
    host: str | None = None  # None = this machine; other machines are planned
    model: str | None = None
    name: str | None = None
    tmux_session: str | None = None  # None = "actl-<project>" on the base's tmux server
    resume: str | None = None  # session id to resume (harness cap "resume")
    # None = no worktree, "" = a worktree named after the agent, else its name; beside the
    # repository (<top>-wt-<slug>), on branch agent/<slug>
    worktree: str | None = None
    join_project: str | None = None  # handled by groups.start; agents.start refuses it as planned
    group: str | None = (
        None  # group id the new agent is assigned to by hand; handled by groups.start
    )
    origin: str = "user"
    refs: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    args: tuple[str, ...] = ()  # extra harness arguments
    x: dict[str, Any] = field(default_factory=dict)
    successor_of: str | None = None  # ref of the agent whose name this one continues
    # "all" | "read": only tools that read files, and of MCP servers only core's own; a harness
    # without cap "read_only" refuses "read"
    tools: str = "all"


@dataclass(frozen=True)
class LaunchSpec:
    """What agents.start hands to Harness.launch."""

    key: str
    ref: str  # "host/key"
    kind: str
    cwd: str  # absolute, existing directory
    run_dir: str  # absolute, 0700, empty, created by agents.start
    hook_argv: tuple[str, ...]  # prefix of the hook command; the harness appends (kind, event)
    env: dict[str, str] = field(default_factory=dict)  # section 3.2, already merged
    prompt: str | None = None
    model: str | None = None
    resume: str | None = None
    args: tuple[str, ...] = ()
    # filled by agents.start when agentctl_core.mcp.server is importable and config [agents] mcp is
    # not false; command from kernel.selfcmd.actl_argv("mcp")
    mcp: dict[str, Any] | None = None
    settings: dict[str, Any] = field(default_factory=dict)  # config section [harness.<kind>]
    # top-level keys that core.launch_settings items add to the harness's settings file; only
    # keys the harness names in plugin_settings_keys
    plugin_settings: dict[str, Any] = field(default_factory=dict)
    tools: str = "all"  # "all" | "read" (StartSpec.tools, kept on the record)


@dataclass(frozen=True)
class Launch:
    """What Harness.launch returns. agents.start writes `files`, then runs `argv` in a new tmux
    window."""

    argv: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)  # added over LaunchSpec.env
    # path relative to run_dir -> text, written 0600
    files: dict[str, str] = field(default_factory=dict)
    window_name: str | None = None
    # False: the harness cannot take a first prompt, so agents.start refuses one
    prompt_in_argv: bool = True
