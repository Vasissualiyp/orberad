"""The Codex harness.

The screen and transcript modules are imported when first needed: the hook entry and start-up load
this package and need neither.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentctl_core.harness.codex import hooks, launch
from agentctl_core.harness.codex import models as listing
from agentctl_core.harness.common import Reader
from agentctl_core.model.types import Agent, Answer, Launch, LaunchSpec, PaneText, Patch

CAPS = "hooks submit resume questions answer scrape transcript around tool_output models"


class Codex(Reader):
    id = "codex"
    reader = "agentctl_core.harness.codex.transcript"
    label = "Codex"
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
        if rec is None:  # every rule depends on what is already known
            return None
        from agentctl_core.harness.codex import scrape

        return scrape.scrape(pane, rec)

    def answer(self, rec: Agent, answer: Answer) -> None:
        from agentctl_core.harness.codex import scrape

        scrape.answer(rec, answer)

    def submit(self, rec: Agent, text: str) -> None:
        from agentctl_core.harness.codex import scrape

        scrape.submit(rec, text)


HARNESS = Codex()
