"""The Claude Code harness: launch, hooks, screen, answers, transcript and subagents.

The modules that read screens and files are imported when first used: the hook entry, which runs
on every event, needs none of them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentctl_core.harness.base import SubInfo
from agentctl_core.harness.claude import hooks, launch, submit
from agentctl_core.harness.claude import models as listing
from agentctl_core.harness.common import Reader
from agentctl_core.kernel import clock
from agentctl_core.model.types import Agent, Answer, Launch, LaunchSpec, PaneText, Patch

CAPS = "hooks submit resume questions answer scrape transcript subagents around tool_output models"
CAPS += " read_only"


class Claude(Reader):
    """Claude Code."""

    id = "claude"
    reader = "agentctl_core.harness.claude.transcript"
    label = "Claude Code"
    caps = frozenset(CAPS.split())
    plugin_settings_keys = launch.PLUGIN_KEYS
    tool_flags = launch.TOOL_FLAGS
    models = staticmethod(listing.models)
    switch_model = staticmethod(listing.switch_model)

    def launch(self, spec: LaunchSpec) -> Launch:
        return launch.build(spec)

    def on_hook(
        self, event: str, payload: Mapping[str, Any], rec: Agent | None = None
    ) -> Patch | None:
        return hooks.map_event(event, payload, rec)

    def scrape(self, pane: PaneText, rec: Agent | None = None) -> Patch | None:
        if rec is None:
            return None
        from agentctl_core.harness.claude import scrape

        return scrape.scrape(pane, rec)

    def subagents(self, rec: Agent) -> tuple[SubInfo, ...]:
        from agentctl_core.harness.claude import subagents

        try:
            return subagents.list_for(rec, clock.SystemClock().now())
        except Exception:  # a broken file must not stop the sweep
            return ()

    def answer(self, rec: Agent, answer: Answer) -> None:
        from agentctl_core.harness.claude import answer as answering

        answering.answer(rec, answer)

    def submit(self, rec: Agent, text: str) -> None:
        submit.submit_to(rec, text, enters=2)


HARNESS = Claude()
