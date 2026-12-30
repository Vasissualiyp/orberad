"""How Claude Code is started: its argv and the settings file that injects the hooks."""

from __future__ import annotations

import json
import os
import shlex
from typing import Any

from agentctl_core.harness import common
from agentctl_core.model.types import Launch, LaunchSpec

SETTINGS_FILE = "claude-settings.json"
MCP_FILE = "claude-mcp.json"
EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "Notification",
    "Stop",
    "StopFailure",
    "SessionEnd",
    "PreToolUse",
    "PostToolUse",
    "PermissionRequest",
)
# PostToolUse is only needed to see that the question dialog was answered.
MATCHERS = {"PostToolUse": "AskUserQuestion"}
# What core.launch_settings items may add to the settings file: never hooks, permissions, env or
# MCP servers, which would go around the human-only rails.
PLUGIN_KEYS = frozenset({"statusLine"})
# StartSpec.tools "read" is an allow-list: these built-in tools, and of MCP servers only core's
# own (--strict-mcp-config with the --mcp-config core writes). A tool Claude Code adds later
# is not in it.
READ_ONLY_TOOLS = "Read,Grep,Glob"
# Flags that would give back what "read" takes away; refused with it in StartSpec.args and in
# [harness.claude] command and args.
TOOL_FLAGS = frozenset(
    {
        "--allowedTools",
        "--allowed-tools",
        "--disallowedTools",
        "--disallowed-tools",
        "--tools",
        "--permission-mode",
        "--permissionMode",
        "--dangerously-skip-permissions",
        "--allow-dangerously-skip-permissions",
        "--settings",
        "--setting-sources",
        "--settingSources",
        "--mcp-config",
        "--mcpConfig",
        "--strict-mcp-config",
        "--strictMcpConfig",
        "--agent",
        "--agents",
        "--plugin-dir",
        "--pluginDir",
        "--plugin-url",
        "--pluginUrl",
        "--add-dir",
        "--addDir",
    }
)
# The hook leaves by itself well before this; `async` keeps the agent from waiting for it.
HOOK_TIMEOUT_S = 4


def hook_settings(hook_argv: tuple[str, ...]) -> dict[str, Any]:
    hooks: dict[str, Any] = {}
    for event in EVENTS:
        command = shlex.join((*hook_argv, "claude", event))
        entry: dict[str, Any] = {
            "hooks": [
                {"type": "command", "command": command, "timeout": HOOK_TIMEOUT_S, "async": True}
            ]
        }
        if event in MATCHERS:
            entry = {"matcher": MATCHERS[event], **entry}
        hooks[event] = [entry]
    return {"hooks": hooks}


def mcp_config(spec: LaunchSpec) -> dict[str, Any]:
    """The server of `spec.mcp`, with the variables that tell it which agent and state it serves."""
    command = list(spec.mcp["command"])
    own = {k: v for k, v in spec.env.items() if k.startswith(("ACTL_", "XDG_"))}
    server = {
        "type": "stdio",
        "command": command[0],
        "args": command[1:],
        "env": {**spec.mcp.get("env", {}), **own},
    }
    return {"mcpServers": {spec.mcp["name"]: server}}


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def build(spec: LaunchSpec) -> Launch:
    argv = [*common.command(spec, "claude")]
    argv += ["--settings", os.path.join(spec.run_dir, SETTINGS_FILE)]
    added = {k: v for k, v in spec.plugin_settings.items() if k in PLUGIN_KEYS}
    files = {SETTINGS_FILE: _json({**added, **hook_settings(spec.hook_argv)})}
    if spec.mcp:
        argv += ["--mcp-config", os.path.join(spec.run_dir, MCP_FILE)]
        files[MCP_FILE] = _json(mcp_config(spec))
    if spec.tools == "read":
        argv += ["--tools", READ_ONLY_TOOLS, "--strict-mcp-config"]
    if spec.model:
        argv += ["--model", spec.model]
    if spec.resume:
        argv += ["--resume", spec.resume]
    argv += spec.args
    if spec.prompt:
        argv += ["--", spec.prompt]  # a prompt may start with "-"
    return Launch(
        argv=tuple(argv),
        files=files,
        window_name=common.window_name("claude", spec.cwd),
        prompt_in_argv=True,
    )
