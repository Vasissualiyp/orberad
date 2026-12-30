"""Codex's models. Switching a running agent is not supported."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from typing import Any

from agentctl_core.harness import common
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Agent, ModelInfo

TIMEOUT_S = 10.0


def models(settings: Mapping[str, Any]) -> tuple[ModelInfo, ...]:
    """`codex debug models`; () when it cannot be asked or says something else."""
    command = common.words(settings, "codex", "command", ["codex"])
    try:
        done = subprocess.run(
            [*command, "debug", "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_S,
            check=True,
        )
        data = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ()
    if isinstance(data, dict):
        data = data.get("models")
    rows = []
    for item in data if isinstance(data, list) else ():
        if not isinstance(item, dict) or item.get("visibility") == "hide":
            continue
        ident = item.get("slug") or item.get("id")
        if isinstance(ident, str) and ident:
            rows.append(ModelInfo(ident, str(item.get("display_name") or ident)))
    return tuple(rows)


def switch_model(rec: Agent, model: str) -> None:
    raise Refused("unsupported", "switching a running Codex agent's model is not supported yet")
