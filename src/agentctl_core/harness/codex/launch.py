"""How Codex is started: hooks, their trust and the MCP server all go in as `-c` options.

No file of the owner is changed, and the flag that skips hook trust is never used: only the hashes
of exactly these commands are trusted, for this one process.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex

from agentctl_core.harness import common
from agentctl_core.model.types import Launch, LaunchSpec

EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PermissionRequest",
    "Stop",
    "Interrupt",
    "SessionEnd",
)
TIMEOUTS = {event: 3 if event in ("SessionEnd", "Interrupt") else 4 for event in EVENTS}
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def snake(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def toml_str(s: str) -> str:
    """A TOML basic string. Not ASCII-escaped: JSON writes an emoji as two surrogate escapes,
    which TOML refuses."""
    return json.dumps(s, ensure_ascii=False).replace("\x7f", "\\u007f")


def trust_hash(event: str, command: str, timeout: int) -> str:
    """The hash Codex computes for a hook of one command, to mark it as reviewed."""
    hook = {"type": "command", "command": command, "timeout": timeout, "async": False}
    data = json.dumps(
        {"event_name": snake(event), "hooks": [hook]},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


def _hook_options(hook_argv: tuple[str, ...]) -> list[str]:
    options: list[str] = []
    trusted = []
    for event in EVENTS:
        command = shlex.join((*hook_argv, "codex", event))
        timeout = TIMEOUTS[event]
        entry = f'{{type="command",command={toml_str(command)},timeout={timeout}}}'
        options += ["-c", f"hooks.{event}=[{{hooks=[{entry}]}}]"]
        key = f"/<session-flags>/config.toml:{snake(event)}:0:0"  # literally, as Codex names it
        digest = trust_hash(event, command, timeout)
        trusted.append(f'"{key}"={{trusted_hash="{digest}"}}')
    # One inline table: Codex ignores the dotted form.
    return [*options, "-c", "hooks.state={" + ",".join(trusted) + "}"]


def _mcp_option(spec: LaunchSpec) -> list[str]:
    if not spec.mcp:
        return []
    command, *args = spec.mcp["command"]
    # Codex passes only a few variables on to an MCP server, so ours are listed.
    ours = {k: v for k, v in spec.env.items() if k.startswith(("ACTL_", "XDG_"))}
    env = {**spec.mcp.get("env", {}), **ours}
    pairs = ",".join(f"{k}={toml_str(v)}" for k, v in env.items() if _KEY.fullmatch(k))
    listed = ",".join(map(toml_str, args))
    value = f"{{command={toml_str(command)},args=[{listed}],env={{{pairs}}}}}"
    return ["-c", f"mcp_servers.{spec.mcp['name']}={value}"]


def build(spec: LaunchSpec) -> Launch:
    argv = [*common.command(spec, "codex")]
    if spec.resume:
        argv.append("resume")
    argv += _hook_options(spec.hook_argv) + _mcp_option(spec)
    if spec.model:
        argv += ["-m", spec.model]
    argv += spec.args
    positional = [value for value in (spec.resume, spec.prompt) if value]
    if positional:
        argv += ["--", *positional]  # a prompt may start with "-"
    return Launch(
        argv=tuple(argv),
        window_name=common.window_name("codex", spec.cwd),
        prompt_in_argv=True,
    )
