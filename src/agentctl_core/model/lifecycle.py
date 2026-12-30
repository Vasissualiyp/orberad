"""What is asked about an agent's life beyond one message, and what is found in past work."""

from dataclasses import dataclass, field
from typing import Any

from agentctl_core.model.fleet import HostRef


@dataclass(frozen=True)
class HandoffSpec:
    """A new agent continues the work of another one. None means: the source's, or the default."""

    kind: str | None = None
    model: str | None = None
    host: str | None = None
    cwd: str | None = None
    note: str = ""  # an extra instruction of the person, <= 4000 characters
    transcript: bool = True  # hand over the conversation beside the brief
    close_source: bool = False  # stop the source once the new agent runs
    mark_old: str | None = None  # "done" | "idle": mark the source so
    expect_since: str | None = None  # state_since of the source as the person saw it


@dataclass(frozen=True)
class TranscriptSize:
    turns: int = 0
    bytes: int = 0
    dropped: int = 0  # oldest turns that would be left out
    source: str = "transcript"  # as TurnPage.source


@dataclass(frozen=True)
class HandoffPreview:
    """What a handoff would do. Reading it changes nothing."""

    source: str  # ref of the source agent
    kinds: tuple[str, ...]  # harnesses that can take over
    hosts: tuple[str, ...]  # machines it can run on
    defaults: dict[str, Any]  # {"kind", "model", "host", "cwd"}; model may be null
    brief: str  # markdown, redacted
    transcript: TranscriptSize = field(default_factory=TranscriptSize)
    warnings: tuple[str, ...] = ()
    group_id: str | None = None  # the new agent joins the source's group
    project_id: str | None = None  # and its project


@dataclass(frozen=True)
class DuplicateSpec:
    """A fresh agent with the parameters of another one; no conversation is copied."""

    prompt: str | None = None  # the only text the new agent gets
    model: str | None = None
    name: str | None = None
    host: str | None = None
    cwd: str | None = None
    expect_since: str | None = None


@dataclass(frozen=True)
class DeleteResult:
    ref: str  # as it was asked for, or host/key when the record was found
    eligible: bool  # dead and not a subagent: it can be deleted
    deleted: bool = False  # always false in a dry run
    code: str = ""  # why not: a refusal code, or "not_found"
    why: str = ""


@dataclass(frozen=True)
class SearchHit:
    ref: str
    turn: str  # Turn.id; pass as around= to the transcript
    snippet: str  # <= 160 characters, redacted
    ts: str = ""
    words: tuple[str, ...] = ()  # the searched words this turn holds


@dataclass(frozen=True)
class SearchResult:
    hits: tuple[SearchHit, ...] = ()  # newest first
    partial: bool = False  # not everything was searched, or the limit cut the list


@dataclass(frozen=True)
class Session:
    """A past or present conversation of a harness, whether or not an agent record holds it."""

    kind: str
    host: str
    session_id: str
    cwd: str
    title: str = ""
    ts: str = ""  # last activity
    ref: str | None = None  # the agent that holds it


@dataclass(frozen=True)
class SessionList:
    sessions: tuple[Session, ...] = ()  # newest first
    partial: bool = False


@dataclass(frozen=True)
class KindInfo:
    id: str
    label: str
    caps: tuple[str, ...] = ()
    default: bool = False


@dataclass(frozen=True)
class StartOptions:
    hosts: tuple[HostRef, ...]
    kinds: tuple[KindInfo, ...]
    recent: tuple[dict[str, Any], ...] = ()  # [{"path", "host", "ts"}], newest first
    projects: tuple[dict[str, Any], ...] = ()  # [{"name", "host", "path", "source"}]
    tmux_sessions: tuple[str, ...] = ()
    next_session: str = ""
    defaults: dict[str, Any] = field(default_factory=dict)  # {"kind", "host", "cwd"}
    # rows of chips from core.start_sources: [{"id", "label", "options": [{"id", "label", "detail",
    # "disabled": reason or None, "fill": {kind host cwd model worktree tmux_session group
    # join_project prompt}}]}]; an option only fills the form
    sources: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class DirListing:
    dir: str
    prefix: str
    entries: tuple[str, ...]
    exists: bool | None


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str = ""
    provider: str = ""
    default: bool = False
    denied: bool = False


@dataclass(frozen=True)
class Upload:
    dir: str  # batch id "YYYYmmdd-HHMMSS-xxxxxx"
    name: str
    rel: str  # path relative to the agent's cwd
    path: str
    bytes: int
    mime: str
    in_cwd: bool


@dataclass(frozen=True)
class OutboxFile:
    name: str
    size: int
    mtime: float
