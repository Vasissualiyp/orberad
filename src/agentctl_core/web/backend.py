"""The only door from the web routes to agents, hosts and groups."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from agentctl_core.model.types import (
    Actor,
    Brief,
    Card,
    DeleteResult,
    DirListing,
    DuplicateSpec,
    Event,
    Fleet,
    HandoffPreview,
    HandoffSpec,
    HostRow,
    KindInfo,  # noqa: F401 - re-exported: it was declared here
    ModelInfo,
    OutboxFile,
    Page,
    PaneText,
    Registry,
    SearchResult,
    SessionList,
    StartOptions,
    StartSpec,
    TurnPage,
    Upload,
    Workspace,
)


@dataclass(frozen=True)
class AgentView:
    card: Card
    record: dict[str, Any]  # codec.to_dict(Agent), redacted free text
    brief: Brief | None = None


@dataclass(frozen=True)
class ToolText:
    text: str
    bytes: int
    truncated: bool


class Backend(Protocol):
    epoch: str

    def fleet(self, *, all: bool = False) -> Fleet: ...
    def agent(self, ref: str) -> AgentView: ...
    def transcript(
        self,
        ref: str,
        *,
        since: str | None = None,
        before: str | None = None,
        limit: int = 40,
        around: str | None = None,
    ) -> TurnPage: ...
    def tool_output(self, ref: str, tool_ref: str) -> ToolText: ...
    def screen(
        self, ref: str, *, lines: int = 200, ansi: bool = True, fit: tuple[int, int] | None = None
    ) -> PaneText: ...
    def start(self, spec: StartSpec) -> Card: ...
    def act(
        self, ref: str, action: str, args: Mapping[str, Any], actor: Actor
    ) -> dict[str, Any]: ...
    def start_options(
        self, *, host: str | None = None, kind: str | None = None
    ) -> StartOptions: ...
    def complete_dir(self, *, host: str | None, path: str) -> DirListing: ...
    def models(self, *, kind: str, host: str | None = None) -> tuple[ModelInfo, ...]: ...
    def hosts(self) -> tuple[HostRow, ...]: ...
    def groups(self) -> Registry: ...
    def group_op(
        self, op: str, args: Mapping[str, Any], actor: Actor, expect_rev: int | None
    ) -> Registry: ...
    def upload(  # noqa: PLR0917 - the frozen signature
        self,
        ref: str,
        name: str,
        chunks: Iterator[bytes],
        length: int,
        batch: str | None,
        actor: Actor,
    ) -> Upload: ...
    def outbox(self, ref: str) -> tuple[OutboxFile, ...]: ...
    def outbox_open(self, ref: str, name: str) -> tuple[Iterator[bytes], int]: ...
    def timeline(
        self,
        scope: str | None,
        start: str,
        end: str,
        kinds: Sequence[str] | None,
        limit: int,
        *,
        cursor: str = "",
    ) -> Page: ...
    def timeline_lanes(
        self, scope: str | None, start: str, end: str, res: int | None
    ) -> dict[str, Any]: ...
    def workspaces(self) -> tuple[Workspace, ...]: ...
    def workspace_save(
        self, id: str, name: str, root: Mapping[str, Any], expect_rev: int | None, actor: Actor
    ) -> Workspace: ...
    def workspace_delete(self, id: str, expect_rev: int | None, actor: Actor) -> None: ...
    def workspace_order(self, ids: Sequence[str], actor: Actor) -> tuple[Workspace, ...]: ...
    def settings(self) -> dict[str, Any]: ...  # {"rev", "values": {owner: {...}}}
    def settings_save(
        self, owner: str, values: Mapping[str, Any], expect_rev: int | None, actor: Actor
    ) -> dict[str, Any]: ...
    def subscribe(self, fn: Callable[[Event], None]) -> Callable[[], None]: ...
    def now(self) -> float: ...
    def features(self) -> dict[str, bool]: ...
    def handoff_preview(self, ref: str, spec: HandoffSpec, actor: Actor) -> HandoffPreview: ...
    def handoff(self, ref: str, spec: HandoffSpec, actor: Actor) -> dict[str, Any]: ...
    def duplicate(self, ref: str, spec: DuplicateSpec, actor: Actor) -> Card: ...
    def delete(self, ref: str, expect_since: str | None, actor: Actor) -> str: ...
    def delete_dead(
        self, refs: Sequence[str], actor: Actor, *, dry_run: bool = False
    ) -> tuple[DeleteResult, ...]: ...
    def revive(self, ref: str, expect_since: str | None, actor: Actor) -> Card: ...
    def search(self, query: str, *, scope: str | None = None, limit: int = 50) -> SearchResult: ...
    def sessions(
        self,
        *,
        host: str | None = None,
        kind: str | None = None,
        cwd: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> SessionList: ...
