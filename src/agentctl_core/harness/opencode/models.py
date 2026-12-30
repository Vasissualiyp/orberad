"""opencode's models, and switching a running agent through our plugin."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from typing import Any

from agentctl_core.harness import common
from agentctl_core.harness.opencode import inbox
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Agent, ModelInfo

TIMEOUT_S = 10.0


def models(settings: Mapping[str, Any]) -> tuple[ModelInfo, ...]:
    """`opencode models`: one provider/model per line; () when it cannot be asked."""
    command = common.words(settings, "opencode", "command", ["opencode"])
    try:
        done = subprocess.run(
            [*command, "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT_S,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    rows = []
    for line in done.stdout.split("\n"):
        provider, slash, model = line.strip().partition("/")
        if slash and provider and model and " " not in line.strip():
            rows.append(ModelInfo(line.strip(), model, provider))
    return tuple(rows)


def switch_model(rec: Agent, model: str) -> None:
    provider, slash, name = model.partition("/")
    if not (slash and provider and name):
        raise Refused("bad_request", "name an opencode model as provider/model")
    if not rec.session_id:
        raise Refused("unsupported", "the agent has no session yet")
    args = {"sessionID": rec.session_id, "model": {"providerID": provider, "id": name}}
    inbox.request(rec, "session.switchModel", args)
