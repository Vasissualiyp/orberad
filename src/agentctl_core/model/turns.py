"""What an agent shows: its screen, its conversation, and a summary of both."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentctl_core.model.agent import Option

ROLES = ("user", "assistant", "tool", "system", "event")
MARKERS = (
    "permission_pending",
    "waiting_input",
    "limit",
    "api_error",
    "background_started",
    "background_done",
    "compact",
    "queued",
    "interrupted",
    "screen",
)


@dataclass(frozen=True)
class PaneText:
    text: str  # requested history + visible rows, trailing blank lines removed
    cols: int | None = None
    rows: int | None = None
    alt: bool = False  # alternate screen (full-screen program): no scrollback
    ansi: bool = False  # text contains SGR escape sequences
    pane_id: str = ""
    ts: float = 0.0
    cursor: tuple[int, int] | None = None  # (x, y) within the visible rows
    fit: bool = False  # captured at the size that was asked for
    fit_why: str = ""  # why not, when a fit was asked for


@dataclass(frozen=True)
class ToolOutput:
    head: str = ""  # <= 20 lines
    tail: str = ""  # <= 5 lines
    lines: int = 0
    bytes: int = 0
    is_error: bool = False
    full_ref: str = ""  # for GET .../tool?ref=


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    kind: str = ""  # "bash" "edit" "read" "search" "web" "agent" "mcp" "other"
    summary: str = ""  # one line, e.g. "$ pytest -q", "Edit src/x.py (+12 -3)"
    input: dict[str, Any] = field(default_factory=dict)  # <= 2 KB, redacted
    output: ToolOutput | None = None  # None while the tool runs
    diff: str | None = None  # unified diff <= 200 lines
    background: bool = False
    subagent: dict[str, Any] | None = None  # {"ref", "title"}


@dataclass(frozen=True)
class Turn:
    id: str  # stable within the agent's conversation; clients replace turns by id
    seq: int = 0  # increasing within one page
    ts: str = ""
    role: str = "assistant"  # one of ROLES
    text: str = ""  # markdown, redacted, <= 8000 characters
    text_truncated: bool = False
    thinking: str | None = None  # <= 400 characters
    tools: tuple[Tool, ...] = ()
    marker: str | None = None  # one of MARKERS
    options: tuple[Option, ...] = ()  # with marker permission_pending / waiting_input
    expect_since: str = ""  # with marker permission_pending
    meta: dict[str, Any] = field(default_factory=dict)  # {"model", "tokens_out", "source_row"}
    html: str | None = None  # server-rendered text, web only (section 13)


@dataclass(frozen=True)
class TurnPage:
    turns: tuple[Turn, ...]
    cursor: str  # opaque; pass as since= to get what follows
    first: str = ""  # opaque; pass as before= to page backwards
    truncated_before: bool = False  # there are older turns: ask with before=first
    partial: bool = False  # the read budget ended before the page was complete
    more: bool = False  # a since= page stopped early; ask again with the new cursor
    reset: bool = False  # the cursor did not fit this conversation: replace everything held
    source: str = "transcript"  # "transcript" | "export" | "screen" | "fake"
    kind: str = ""
    key: str = ""


@dataclass(frozen=True)
class Brief:
    """Current state of one agent, derived from the record and the newest turns (planned beyond the
    record fields)."""

    ref: str
    state: str
    word: str
    since: str
    task: str = ""
    last_prompt: str = ""
    now: str = ""  # what it is doing
    # {"type": "permission"|"question"|"limit"|"background"|"error", "text", ...}
    blocked_on: dict[str, Any] | None = None
    last_tools: tuple[dict[str, Any], ...] = ()
    files_touched: tuple[dict[str, Any], ...] = ()
    source: str = "record"
