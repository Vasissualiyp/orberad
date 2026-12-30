"""One agent as it is stored: the record, what it waits for, and what a hook may change."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STATES = (
    "working",
    "waiting_input",
    "needs_permission",
    "done",
    "idle",
    "error",
    "limited",
    "dead",
)
WORDS = (*STATES, "background")  # display words: a derived "background" and the stored states
ATTENTION_STATES = ("waiting_input", "needs_permission", "error", "limited")
MARK_STATES = ("done", "idle", "working")
SURFACES = ("cli", "web", "tui", "mcp", "hook", "core")  # plus "plugin:<id>"


@dataclass(frozen=True)
class TmuxLoc:
    socket: str  # absolute socket path of the tmux server
    server_pid: int | None = None
    pane_id: str = ""  # "%12"
    session: str = ""
    window: int | None = None
    window_name: str = ""
    pane: int | None = None


@dataclass(frozen=True)
class Mark:
    state: str  # one of MARK_STATES
    at: str
    base_state: str  # the record's state when marked
    base_since: str  # the record's state_since when marked; the mark holds while both are unchanged


@dataclass(frozen=True)
class Limit:
    text: str = ""
    reset_at: float | None = None  # epoch seconds when the harness says the limit ends
    window: str | None = None


@dataclass(frozen=True)
class Usage:
    working_s: float = 0.0  # summed time in state working
    turns: int = 0  # completed working periods


@dataclass(frozen=True)
class Option:
    n: int  # 1-based, as typed into the harness
    label: str
    value: str = ""
    description: str = ""


@dataclass(frozen=True)
class QuestionPart:
    key: str  # "q0", "q1", ...
    text: str
    title: str = ""
    kind: str = "choice"  # "choice" | "text" | "number"
    options: tuple[Option, ...] = ()
    multi: bool = False
    custom: bool = True  # a typed answer is accepted
    required: bool = True


@dataclass(frozen=True)
class Question:
    kind: str  # dialect: "claude" | "codex" | "form" | "screen" | "fake"
    parts: tuple[QuestionPart, ...]
    id: str = ""
    title: str = ""


@dataclass(frozen=True)
class Permission:
    text: str  # the prompt as the harness shows it
    options: tuple[Option, ...] = ()  # e.g. 1 Yes / 2 Yes, and don't ask again / 3 No
    expect_since: str = ""  # state_since of the record when read; an answer must echo it
    id: str = ""  # request id (opencode), or a hash of the tool call (claude, codex)
    input: str = ""  # the values of the tool input that `text` does not show whole, redacted
    whole: bool = False  # nothing of what is approved was cut or left out of `text` and `input`


@dataclass(frozen=True)
class Prompt:
    """What an agent waits for now, as a person is shown it (agents.shown)."""

    ref: str
    name: str
    kind: str  # "permission" | "question" | "screen" (a menu read off the terminal)
    since: str  # state_since; give it back as expect_since
    text: str
    input: str
    options: tuple[Option, ...]  # of a permission
    parts: tuple[QuestionPart, ...]  # of a question
    whole: bool  # everything a permission approves is in `text` and `input`
    digest: str


@dataclass(frozen=True)
class Agent:
    """One agent record: <state>/records/<key>.json. Unknown top-level keys are kept in `extra` and
    written back."""

    key: str
    host: str
    kind: str
    v: int = 1
    rev: int = 0
    state: str = "idle"
    state_since: str = ""
    source: str = ""  # who wrote last: "start" "hook" "scrape" "cli" "web" "mcp" ...
    session_id: str | None = None
    transcript_path: str | None = None
    pid: int | None = None
    tmux: TmuxLoc | None = None
    run_dir: str | None = None
    cwd: str = ""
    project: str = ""  # name of the git top directory, else of cwd
    branch: str = ""
    model: str | None = None
    name: str | None = None
    name_seq: int | None = None
    task: str = ""  # first prompt, one line, <= 80
    summary: str = ""
    attention: str = ""  # what the agent needs, <= 500; empty unless state in ATTENTION_STATES
    question: Question | None = None  # only while waiting_input
    permission: Permission | None = None  # only while needs_permission
    limit: Limit | None = None  # only while limited
    error_kind: str | None = None  # "auth" | None; only while error
    background: str = ""  # "1 monitor · 2 shells" while background work runs after a turn
    last_prompt: str = ""  # <= 500
    last_output: str = ""  # <= 800
    started_at: str = ""
    last_event_at: str = ""
    last_user_at: str | None = None
    seen_at: str | None = None
    pinned: bool = False
    tags: tuple[str, ...] = ()
    label: str | None = None
    mark: Mark | None = None
    origin: str = "user"  # why it exists: a free slug ("user", "web", "mcp", a plugin id)
    # {namespace: id}: a key is the id of the plugin that owns it, a value at most 200
    # characters of [A-Za-z0-9_./:-], e.g. {"planner": "task/bridge/t101"}
    refs: dict[str, str] = field(default_factory=dict)
    # "host/key" of the agent that started this one, "unknown" for one nobody can name
    spawned_by: str | None = None
    # who asked for the start, written once: "person" | "plugin:<id>" | "cli" | "agent" |
    # "unknown"; "" = not said (before 1.14, or found, not started)
    started_by: str = ""
    tools: str = "all"  # "all" | "read": what it was started with; a revive keeps it
    parent: str | None = None  # key of the owning agent on the same host (subagents)
    usage: Usage = field(default_factory=Usage)
    startup_idle: bool = False
    handoff_from: dict[str, Any] | None = None  # {"ref", "sid", "id", "kind"} of the source
    handoff_to: tuple[dict[str, Any], ...] = ()  # the same of each successor, newest last
    duplicate_of: dict[str, Any] | None = None  # {"ref", "sid", "at"}
    dismissed_since: str | None = None  # state_since when a person dismissed it
    x: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict, metadata={"flatten": True})


# Fields a harness patch (hook or scrape) may never write. Surfaces write them through
# agents.records.
USER_FIELDS = (
    "pinned",
    "tags",
    "label",
    "seen_at",
    "mark",
    "name",
    "name_seq",
    "origin",
    "refs",
    "spawned_by",
    "started_by",
    "tools",
    "handoff_from",
    "handoff_to",
    "duplicate_of",
    "dismissed_since",
    "x",
)
# Fields only the record store itself writes.
STORE_FIELDS = ("key", "host", "kind", "v", "rev", "state_since", "usage", "extra")


@dataclass(frozen=True)
class Patch:
    """What a harness learned from one hook call or one screen read."""

    event: str  # harness event name ("Stop") or "scrape"; goes to the journal
    state: str | None = None  # new state; None = unchanged
    # record fields to set (USER_FIELDS/STORE_FIELDS are dropped)
    fields: dict[str, Any] = field(default_factory=dict)
    # may bring back a dead or tombstoned record (a person using the session again)
    reviving: bool = False
    # write nothing when the record is already working (tool-call storms)
    skip_if_working: bool = False
    # (boot id, start time in seconds) of the hook process; an older hook than the one that set the
    # state changes no state (set by the hook entry; None for screen reads)
    order: tuple[str, float] | None = None
