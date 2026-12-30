"""Many agents together: cards, hosts, groups and projects."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentctl_core.kernel.types import Event
from agentctl_core.model.agent import Limit, Permission, Question

__all__ = [
    "Assignment",
    "Card",
    "Event",
    "Fleet",
    "Group",
    "GroupRef",
    "GroupRow",
    "HostRef",
    "HostRow",
    "LayoutEntry",
    "Project",
    "Registry",
]


@dataclass(frozen=True)
class HostRef:
    name: str
    local: bool = False
    colour: int | None = None  # xterm-256 index


@dataclass(frozen=True)
class HostRow:
    name: str
    local: bool = False
    up: bool = True
    stale: bool = False  # data is older than one poll because the host did not answer
    error: str | None = None
    age_s: float | None = None  # age of the newest data
    colour: int | None = None
    group: str | None = None
    number: str | None = None
    kind: str | None = None  # "laptop" "desktop" "server" ... free text from config
    mode: str = "node"  # "node" | "agentless" | "off"
    interactive: bool = True
    tmux: bool = True
    version: str | None = None  # actl version on that host
    counts: dict[str, int] = field(default_factory=dict)  # agents per display word
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GroupRef:
    id: str
    name: str
    colour: int


@dataclass(frozen=True)
class Card:
    """The projection of a record that lists, graphs and chats show. Cheap to diff; no free text
    beyond caps."""

    ref: str
    host: str
    key: str
    sid: str
    kind: str
    state: str
    word: str  # one of WORDS (mark applied)
    state_since: str
    title: str = ""  # label, else summary, else short_title(task); one line <= 120
    attention: str = ""  # one line <= 160
    task: str = ""  # the first prompt, one line <= 80: the title may be a short form of it
    place: str = ""  # "repo", "repo/wt:branch", "~"
    cwd: str = ""
    branch: str = ""
    model: str | None = None
    name: str | None = None
    name_derived: bool = False
    group_id: str | None = None
    project_id: str | None = None
    main: bool = True  # false for subagents and pane leftovers
    parent: str | None = None  # ref of the owning card
    sub: bool = False
    host_stale: bool = False
    pinned: bool = False
    label: str | None = None
    mark: str | None = None  # mark state while it holds
    unseen: bool = False  # done and not looked at since
    origin: str = "user"
    refs: dict[str, str] = field(default_factory=dict)
    question: Question | None = None
    permission: Permission | None = None
    limit: Limit | None = None
    background: str = ""
    started_at: str = ""
    last_event_at: str = ""
    spawned_by: str | None = None
    started_by: str = ""  # as on the record (contract 8.4); "" = not said
    handoff_from: dict[str, Any] | None = None  # {"ref", "sid", "id", "kind"}
    handoff_to: tuple[dict[str, Any], ...] = ()  # the same of each successor, newest last
    dismissed: bool = False  # a person put it out of sight; lists leave it out
    resumable: bool = False  # dead with a session that its harness may resume
    x: dict[str, Any] = field(default_factory=dict)  # card.x.<plugin> from core.card_fields


@dataclass(frozen=True)
class Group:
    id: str
    name: str
    colour: int
    order: int = 0
    collapsed: bool = False  # default; surfaces keep their own override
    source: str = "manual"  # "manual" | "auto" | "rule"
    created: str = ""
    archived: bool = False
    description: str = ""
    keywords: tuple[str, ...] = ()
    # [{"type": "git_common"|"cwd_prefix"|"project"|<plugin rule>, "host": "*", "value": "..."}]
    rules: tuple[dict[str, Any], ...] = ()
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GroupRow:
    """A group as the fleet shows it: the registry group plus counts of the cards of the answer."""

    id: str
    name: str
    colour: int
    colour_hex: str
    order: int = 0
    collapsed: bool = False
    source: str = "manual"
    counts: dict[str, int] = field(default_factory=dict)  # display word -> number of cards
    dormant: bool = False  # no live member
    description: str = ""


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    group: str  # group id
    members: tuple[str, ...] = ()  # agent refs
    collapsed: bool = False
    colour: int | None = None
    master: str | None = None  # ref of the member that folds the others
    created: str = ""
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LayoutEntry:
    x: float
    y: float
    r: float | None = None
    at: str = ""
    by: str = ""


@dataclass(frozen=True)
class Assignment:
    group: str
    source: str = "manual"  # "manual" | "rule" | "auto"
    why: str = ""
    at: str = ""
    by: str = ""


@dataclass(frozen=True)
class Registry:
    rev: int = 0
    updated_at: str | None = None
    stale: bool = False  # this copy could not be refreshed from the hub
    groups: tuple[Group, ...] = ()
    assign: dict[str, Assignment] = field(default_factory=dict)  # agent ref -> assignment
    projects: tuple[Project, ...] = ()
    projects_rev: int = 0
    # group id (or "__none") -> position
    layout: dict[str, LayoutEntry] = field(default_factory=dict)
    layout_rev: int = 0
    # removed group id -> the group it went into (merge), None when removed; follow the chain
    gone: dict[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class Fleet:
    cards: tuple[Card, ...]  # ranked
    rev: int  # changes whenever anything below changes (except ages)
    epoch: str  # changes when the serving process restarts
    ts: str = ""
    all: bool = False  # subagents included
    hidden_count: int = 0  # non-main cards left out (0 when all)
    dismissed_count: int = 0
    hosts: tuple[HostRow, ...] = ()
    groups: tuple[GroupRow, ...] = ()
    groups_stale: bool = False
    projects: tuple[Project, ...] = ()
    projects_rev: int = 0
    layout: dict[str, LayoutEntry] = field(default_factory=dict)
    layout_rev: int = 0
    x: dict[str, Any] = field(default_factory=dict)
