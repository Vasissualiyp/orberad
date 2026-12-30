"""The opencode harness: a private server per agent that reports through our plugin.

The shared screen and transcript modules are imported where they are used, so that the hook entry
stays light.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from agentctl_core.harness.base import SubInfo
from agentctl_core.harness.common import Reader
from agentctl_core.harness.opencode import hooks, inbox, launch, store
from agentctl_core.harness.opencode import models as listing
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.model.types import Agent, Answer, Launch, LaunchSpec, PaneText, Patch

CAPS = "hooks submit resume questions answer server_answers scrape transcript subagents around"
CAPS += " tool_output models"
ENTER_PAUSE_S = 0.3  # one Enter submits
clock: Clock = SystemClock()  # replaced in tests


class Opencode(Reader):
    id = "opencode"
    reader = "agentctl_core.harness.opencode.store"
    label = "opencode"
    caps = frozenset(CAPS.split())
    models = staticmethod(listing.models)
    switch_model = staticmethod(listing.switch_model)

    def launch(self, spec: LaunchSpec) -> Launch:
        return launch.build(spec)

    def on_hook(
        self, event: str, payload: Mapping[str, Any], rec: Agent | None = None
    ) -> Patch | None:
        return hooks.map_event(event, payload, rec)

    def scrape(self, pane: PaneText, rec: Agent | None = None) -> Patch | None:
        """Only what no event says: a usage limit and an expired login."""
        if rec is None:
            return None
        from agentctl_core.harness import prompts

        return prompts.problem(self.id, pane.text, rec, time.time())

    def subagents(self, rec: Agent) -> tuple[SubInfo, ...]:
        return store.children(rec, time.time())

    def answer(self, rec: Agent, answer: Answer) -> None:
        inbox.answer(rec, answer, clock=clock)

    def submit(self, rec: Agent, text: str) -> None:
        from agentctl_core.harness import prompts

        prompts.type_in(rec, text, clock, ENTER_PAUSE_S)


HARNESS = Opencode()
