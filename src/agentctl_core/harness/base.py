from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from agentctl_core.model.types import Agent, Answer, Launch, LaunchSpec, PaneText, Patch, TurnPage

CAPS = frozenset(
    {
        "hooks",
        "resume",
        "questions",
        "models",
        "server_answers",
        "subagents",
        "transcript",
        "submit",
        "answer",
        "scrape",
        "around",
        "tool_output",
        "read_only",
    }
)


@dataclass(frozen=True)
class SubInfo:
    """One subagent a harness found for a live record (cap "subagents")."""

    id: str  # harness id of the subagent: [A-Za-z0-9_-]{1,48}
    state: str  # "working" | "done" | "error"
    title: str = ""  # description or agent type, one line <= 80
    prompt: str = ""  # opening prompt <= 500
    last_output: str = ""  # <= 800
    model: str | None = None
    transcript_path: str = ""  # file of its conversation, or "" (opencode: read by session id)
    session_id: str = ""  # opencode child session id
    started_at: str = ""  # ISO
    last_event_at: str = ""  # ISO of the last write
    attention: str = ""  # error text when state == "error"


class Harness(Protocol):
    """One per harness kind, contributed to core.harnesses. Every method but launch may be called in
    a short-lived process (the hook entry) and must not start threads or touch the network."""

    id: str  # the kind: "claude", "fake", ...
    label: str  # "Claude Code"
    caps: frozenset[str]  # subset of CAPS

    def launch(self, spec: LaunchSpec) -> Launch: ...

    def on_hook(
        self, event: str, payload: Mapping[str, Any], rec: Agent | None = None
    ) -> Patch | None: ...

    def scrape(self, pane: PaneText, rec: Agent | None = None) -> Patch | None: ...

    def transcript(
        self, rec: Agent, cursor: str | None = None, limit: int = 40, *, before: str | None = None
    ) -> TurnPage: ...

    def answer(self, rec: Agent, answer: Answer) -> None: ...

    def submit(self, rec: Agent, text: str) -> None: ...

    # Optional methods, called only when the cap is in `caps`:
    #   transcript(rec, cursor=None, limit=40, *, before=None, around=None) -> TurnPage
    #       cap "around": accepts around=<turn id>
    #   tool_output(rec, ref: str) -> dict  {"text": str, "bytes": int, "truncated": bool}
    #       cap "tool_output"; NotFound if unknown
    #   subagents(rec) -> tuple[SubInfo, ...]  cap "subagents"; never raises (returns ())
    #   models(settings) -> tuple[ModelInfo, ...]  cap "models"; settings is [harness.<kind>]
    #   switch_model(rec, model: str) -> None  cap "models"; Refused("unsupported") when it cannot
