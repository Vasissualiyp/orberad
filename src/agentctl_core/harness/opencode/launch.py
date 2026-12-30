"""How opencode is started: its argv and the environment that adds our plugin and MCP server.

Nothing of the user's is changed: OPENCODE_CONFIG_CONTENT is merged over their configuration.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agentctl_core.harness import common
from agentctl_core.kernel.errors import HarnessError
from agentctl_core.model.types import Launch, LaunchSpec

PLUGIN_DIR = Path(__file__).resolve().parent / "plugin"
INBOX, REPLIES = "oc-inbox", "oc-replies"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def build(spec: LaunchSpec) -> Launch:
    if not (PLUGIN_DIR / "index.js").is_file():
        raise HarnessError(f"the opencode plugin is missing from {PLUGIN_DIR}")
    argv = [*common.command(spec, "opencode"), "--standalone"]
    if spec.resume:
        argv += ["--session", spec.resume]
    argv += spec.args
    if spec.prompt:
        argv.append(f"--prompt={spec.prompt}")  # one word: a prompt may start with "-"
    content: dict[str, Any] = {"plugins": [str(PLUGIN_DIR)]}
    if spec.model:
        content["model"] = spec.model  # the TUI has no --model
    if spec.mcp:
        server = {"type": "local", "command": list(spec.mcp["command"])}
        content["mcp"] = {"servers": {spec.mcp["name"]: server}}
    env = {
        "OPENCODE_CONFIG_CONTENT": _json(content),
        "ACTL_OC_HOOK": _json([*spec.hook_argv, "opencode"]),
        "ACTL_OC_INBOX": os.path.join(spec.run_dir, INBOX),
        "ACTL_OC_REPLIES": os.path.join(spec.run_dir, REPLIES),
        "ACTL_OC_SESSION": spec.resume or "",
    }
    return Launch(
        argv=tuple(argv),
        env=env,
        files={f"{INBOX}/.keep": "", f"{REPLIES}/.keep": ""},
        window_name=common.window_name("opencode", spec.cwd),
        prompt_in_argv=True,
    )
