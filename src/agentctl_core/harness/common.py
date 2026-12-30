"""What the Claude Code, Codex and opencode harnesses share: their command settings, window name
and transcript readers."""

from __future__ import annotations

import importlib
import os
import shlex
from collections.abc import Mapping
from typing import Any

from agentctl_core.kernel.errors import HarnessError
from agentctl_core.model.types import Agent, LaunchSpec, TurnPage


def words(settings: Mapping[str, Any], kind: str, name: str, default: list[str]) -> list[str]:
    """A config value that is an array of strings, or one command line."""
    value = settings.get(name, default)
    if isinstance(value, str):
        try:
            return shlex.split(value)
        except ValueError as error:
            raise HarnessError(f"harness.{kind}.{name}: {error}") from None
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise HarnessError(f"harness.{kind}.{name} must be an array of strings")
    return list(value)


def command(spec: LaunchSpec, kind: str) -> list[str]:
    """The start of a harness's argv: `command` and `args` of [harness.<kind>]."""
    start = words(spec.settings, kind, "command", [kind])
    if not start:
        raise HarnessError(f"harness.{kind}.command is empty")
    return [*start, *words(spec.settings, kind, "args", [])]


def window_name(kind: str, cwd: str) -> str:
    return f"{kind}:{os.path.basename(cwd.rstrip('/')) or '/'}"


class Reader:
    """transcript and tool_output of a harness, from the module named by `reader` (page() and
    tool_output()): imported when first used, so that the hook entry stays light."""

    reader = ""

    def transcript(
        self,
        rec: Agent,
        cursor: str | None = None,
        limit: int = 40,
        *,
        before: str | None = None,
        around: str | None = None,
    ) -> TurnPage:
        return importlib.import_module(self.reader).page(rec, cursor, limit, before, around)

    def tool_output(self, rec: Agent, ref: str) -> dict[str, Any]:
        return importlib.import_module(self.reader).tool_output(rec, ref)
