"""The backend over this machine's agents. What the base cannot do yet raises
`NotImplementedError("planned: ...")`."""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from agentctl_core import __version__, agents
from agentctl_core.agents import rails, records, uploads
from agentctl_core.agents.lifecycle import continue_one
from agentctl_core.harness import registry
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import NotFound, Refused, TmuxError
from agentctl_core.model import ids as modelids
from agentctl_core.model.card import rank, record_view
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import (
    Actor,
    Agent,
    Answer,
    Card,
    DeleteResult,
    DuplicateSpec,
    Event,
    Fleet,
    HandoffPreview,
    HandoffSpec,
    HostRow,
    Page,
    PaneText,
    Registry,
    SearchResult,
    SessionList,
    StartSpec,
    TurnPage,
    Workspace,
)
from agentctl_core.notify import webpush
from agentctl_core.timeline import remote
from agentctl_core.web.backend import (
    AgentView,
    DirListing,
    ModelInfo,
    OutboxFile,
    StartOptions,
    ToolText,
    Upload,
)
from agentctl_core.web.cardfields import CardFields, Refresher
from agentctl_core.web.hostfields import HostFields, local_conf
from agentctl_core.web.refs import Refs
from agentctl_core.web.settingsfile import SettingsFile
from agentctl_core.workspaces import hub as workspaces_hub

FINISHED = ("done", "idle", "dead")  # words whose agents may be closed without a confirmation


def _planned(what: str) -> NotImplementedError:
    return NotImplementedError(f"planned: {what}")


class AgentsBackend:
    """`core.backend` over the agent operations. `bus` carries the journal's `agent.*` events."""

    def __init__(self, bus: Any) -> None:
        self.epoch = secrets.token_hex(3)
        self._bus = bus
        self._lock = threading.Lock()
        self._rev = 0
        self._signature: Any = None
        self.card_fields = CardFields()  # the plugins' come in when the start is over
        self._listeners: list[Callable[[Event], None]] = []
        self.host_fields = HostFields()
        self.refs = Refs()

    def _card(self, rec: Agent) -> Card:
        return records.card(rec, extra_x=self.card_fields.of(rec))

    # -- reading ---------------------------------------------------------------------------------

    def fleet(self, *, all: bool = False) -> Fleet:
        cards = rank(self._card(r) for r in agents.list_agents())
        hosts = self._hosts(cards)
        signature = to_dict([cards, hosts])
        with self._lock:
            if signature != self._signature:
                self._signature = signature
                self._rev += 1
            rev = self._rev
        hidden = 0 if all else sum(1 for c in cards if not c.main)
        return Fleet(
            tuple(c for c in cards if all or c.main),
            rev=rev,
            epoch=self.epoch,
            ts=iso(self.now()),
            all=all,
            hidden_count=hidden,
            dismissed_count=sum(1 for c in cards if c.dismissed),
            hosts=hosts,
        )

    def _hosts(self, cards: Sequence[Card]) -> tuple[HostRow, ...]:
        counts: dict[str, int] = {}
        for card in cards:
            if card.main:
                counts[card.word] = counts.get(card.word, 0) + 1
        name = records.context().host
        rows = (HostRow(name, local=True, version=__version__, counts=counts),)
        return self.host_fields.apply(rows, local_conf)

    def hosts(self) -> tuple[HostRow, ...]:
        return self._hosts([self._card(r) for r in agents.list_agents()])

    def agent(self, ref: str) -> AgentView:
        rec = agents.get(ref)
        return AgentView(self._card(rec), redact.value(record_view(rec)))

    def transcript(
        self,
        ref: str,
        *,
        since: str | None = None,
        before: str | None = None,
        limit: int = 40,
        around: str | None = None,
    ) -> TurnPage:
        rec = agents.get(ref)
        harness = registry.get(rec.kind)
        if around is not None:
            if "around" not in harness.caps:
                text = "this agent's conversation cannot be opened at one turn"
                raise Refused("unsupported", text)
            return harness.transcript(rec, None, limit, around=around)
        return harness.transcript(rec, since, limit, before=before)

    def tool_output(self, ref: str, tool_ref: str) -> ToolText:
        rec = agents.get(ref)
        harness = registry.get(rec.kind)
        if "tool_output" not in harness.caps:
            raise Refused("unsupported", "this agent's tool output cannot be read")
        return ToolText(**harness.tool_output(rec, tool_ref))

    def screen(
        self, ref: str, *, lines: int = 200, ansi: bool = True, fit: tuple[int, int] | None = None
    ) -> PaneText:
        extra = {} if fit is None else {"fit": fit}
        return agents.peek(ref, actor=Actor("web"), lines=lines, ansi=ansi, **extra)

    def start_options(self, *, host: str | None = None, kind: str | None = None) -> StartOptions:
        self._here(host)
        return agents.start_options(kind=kind)

    def _here(self, host: str | None) -> None:
        if host not in (None, records.context().host):
            raise Refused("unsupported", "other machines are planned")

    def subscribe(self, fn: Callable[[Event], None]) -> Callable[[], None]:
        undo = self._bus.subscribe("agent.*", fn, name="backend")
        with self._lock:
            self._listeners.append(fn)

        def unsubscribe() -> None:
            undo()
            with self._lock:
                if fn in self._listeners:
                    self._listeners.remove(fn)

        return unsubscribe

    def cards_changed(self, refs: frozenset[str] | None) -> None:
        """Card fields of these agents (None: all) were computed again: tell the subscribers, as
        a change of those agents would."""
        with self._lock:
            listeners = list(self._listeners)
        event = Event("agent.cards", {"refs": None if refs is None else sorted(refs)})
        for fn in listeners:
            fn(event)

    def now(self) -> float:
        return records.context().clock.now()

    # -- acting ----------------------------------------------------------------------------------

    def start(self, spec: StartSpec) -> Card:
        return self._card(agents.start(spec))

    def act(self, ref: str, action: str, args: Mapping[str, Any], actor: Actor) -> dict[str, Any]:
        if action == "send":
            rec, refs = self._send(ref, args, actor)
            return {"sent": True, "card": self._card(rec), **({"refs": refs} if refs else {})}
        if action == "kill":
            return {"killed": True, "card": self._card(self._kill(ref, args, actor))}
        if action == "seen":
            return self._seen(ref, args, actor)
        if action in ("mark", "pin", "label", "name"):
            field, key = {"mark": ("mark", "state"), "pin": ("pinned", "pinned")}.get(
                action, (action, action)
            )
            if key not in args:
                raise Refused("bad_request", f"{key} is missing")
            rec = agents.set_user_fields(ref, {field: args[key]}, actor=actor)
            return {"card": self._card(rec)}
        if action == "answer":
            return {"answered": True, "card": self._card(self._answer(ref, args, actor))}
        if action in ("dismiss", "undismiss"):
            return self._dismiss(ref, action, args, actor)
        if action == "continue":
            return {"card": self._card(self._continue(ref, actor))}
        if action == "model":
            return {"card": self._card(self._model(ref, args, actor))}
        raise Refused("bad_request", f"unknown action {action!r}")

    def _send(
        self, ref: str, args: Mapping[str, Any], actor: Actor
    ) -> tuple[Agent, dict[str, list[str]]]:
        text = args.get("text")
        if not isinstance(text, str):
            raise Refused("bad_request", "text must be a text")
        rec = agents.get(ref)
        typed = text
        text, refs = self._expanded(text, actor, rec)
        text = uploads.compose(text, args.get("attachments") or (), ref=rec)
        try:
            since = args.get("expect_since")
            sent = agents.send(rec, text, actor=actor, expect_since=since, typed=typed)
            return sent, refs
        except TmuxError:  # the pane may have closed while we typed
            if records.pane_of(records.server_of(rec), rec) is None:
                raise NotFound("pane is gone") from None
            raise

    def _expanded(self, text: str, actor: Actor, rec: Agent) -> tuple[str, dict[str, list[str]]]:
        """A person's message with the data of its references; anybody else's as it is."""
        if rails.person(actor) or (actor.surface == "web" and actor.agent is None):
            return self.refs.expand(
                text, {"ref": modelids.ref(rec.host, rec.key), "host": rec.host}
            )
        return text, {}

    def _continue(self, ref: str, actor: Actor) -> Agent:
        """One limited agent; `agents.continue_` is for all of them at once."""
        return continue_one(ref, actor=actor)

    def _model(self, ref: str, args: Mapping[str, Any], actor: Actor) -> Agent:
        model = args.get("model")
        if not isinstance(model, str) or not model:
            raise Refused("bad_request", "model is missing")
        rec = agents.get(ref)
        rails.check(actor, "model", rec, args.get("expect_since"))
        return agents.set_model(rec, model, actor=actor)

    def _answer(self, ref: str, args: Mapping[str, Any], actor: Actor) -> Agent:
        expect, parts = args.get("expect_since"), args.get("parts") or ()
        if not isinstance(expect, str) or not isinstance(parts, (list, tuple)):
            raise Refused("bad_request", "expect_since or parts is missing or wrong")
        choice = None if args.get("choice") is None else str(args["choice"])
        answer = Answer(choice=choice, label=str(args.get("label") or ""), parts=tuple(parts))
        return agents.answer(ref, answer, actor=actor, expect_since=expect)

    def _kill(self, ref: str, args: Mapping[str, Any], actor: Actor) -> Agent:
        expect = args.get("expect_since")
        rec = agents.get(ref)
        card = self._card(rec)
        current = expect is None or expect == rec.state_since  # a stale look is told first
        named = args.get("confirm_sid")
        if current and named != card.sid and (named is not None or card.word not in FINISHED):
            raise Refused("confirm_required", f"confirm by naming the agent: {card.sid}")
        return agents.kill(rec, actor=actor, expect_since=expect)

    def _seen(self, ref: str, args: Mapping[str, Any], actor: Actor) -> dict[str, Any]:
        rec = agents.get(ref)
        expect = args.get("expect_since")
        if expect is not None and expect != rec.state_since:
            return {"seen": False, "why": "the agent has moved on", "card": self._card(rec)}
        rec = agents.set_user_fields(rec, {"seen_at": True}, actor=actor)
        return {"seen": True, "card": self._card(rec)}

    def _dismiss(
        self, ref: str, action: str, args: Mapping[str, Any], actor: Actor
    ) -> dict[str, Any]:
        rec = agents.get(ref)
        rails.check(actor, "dismiss", rec, args.get("expect_since"))
        value = True if action == "dismiss" else None
        return {"card": self._card(agents.set_user_fields(rec, {"dismissed": value}, actor=actor))}

    def features(self) -> dict[str, bool]:
        names = "answer uploads outbox search sessions handoff duplicate delete revive model_switch"
        found = dict.fromkeys((*names.split(), "fit", "settings", "timeline", "workspaces"), True)
        found["notify"] = webpush.available()
        found["plugins"] = True
        return found

    # -- an agent's life and past work ---------------------------------------------------------

    def handoff_preview(self, ref: str, spec: HandoffSpec, actor: Actor) -> HandoffPreview:
        return agents.handoff_preview(ref, spec, actor=actor)

    def handoff(self, ref: str, spec: HandoffSpec, actor: Actor) -> dict[str, Any]:
        new = agents.handoff(ref, spec, actor=actor)
        return {"card": self._card(new), "from": self._card(agents.get(ref))}

    def duplicate(self, ref: str, spec: DuplicateSpec, actor: Actor) -> Card:
        return self._card(agents.duplicate(ref, spec, actor=actor))

    def delete(self, ref: str, expect_since: str | None, actor: Actor) -> str:
        return agents.delete(ref, actor=actor, expect_since=expect_since)

    def delete_dead(
        self, refs: Sequence[str], actor: Actor, *, dry_run: bool = False
    ) -> tuple[DeleteResult, ...]:
        return agents.delete_dead(refs, actor=actor, dry_run=dry_run)

    def revive(self, ref: str, expect_since: str | None, actor: Actor) -> Card:
        return self._card(agents.revive(ref, actor=actor, expect_since=expect_since))

    def search(self, query: str, *, scope: str | None = None, limit: int = 50) -> SearchResult:
        if scope and scope.startswith("group:"):
            raise _planned("groups")
        if scope and scope.startswith("host:"):
            self._here(scope.removeprefix("host:"))
            scope = None
        return agents.search(query, refs=[scope] if scope else None, limit=limit)

    def sessions(
        self,
        *,
        host: str | None = None,
        kind: str | None = None,
        cwd: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> SessionList:
        return agents.sessions(host=host, kind=kind, cwd=cwd, query=query, limit=limit)

    def complete_dir(self, *, host: str | None, path: str) -> DirListing:
        self._here(host)
        return agents.complete_dir(path)

    def models(self, *, kind: str, host: str | None = None) -> tuple[ModelInfo, ...]:
        self._here(host)
        return agents.model_catalogue(kind)

    def groups(self) -> Registry:
        raise _planned("groups")

    def group_op(
        self, op: str, args: Mapping[str, Any], actor: Actor, expect_rev: int | None
    ) -> Registry:
        raise _planned("groups")

    def upload(  # noqa: PLR0917 - the frozen signature
        self,
        ref: str,
        name: str,
        chunks: Iterator[bytes],
        length: int,
        batch: str | None,
        actor: Actor,
    ) -> Upload:
        return agents.upload(ref, name, chunks, length=length, batch=batch, actor=actor)

    def outbox(self, ref: str) -> tuple[OutboxFile, ...]:
        return agents.outbox_list(ref)

    def outbox_open(self, ref: str, name: str) -> tuple[Iterator[bytes], int]:
        return agents.outbox_open(ref, name)

    def timeline(
        self,
        scope: str | None,
        start: str,
        end: str,
        kinds: Sequence[str] | None,
        limit: int,
        *,
        cursor: str = "",
    ) -> Page:
        return remote.page(scope, (start, end), kinds, limit, cursor)

    def timeline_lanes(
        self, scope: str | None, start: str, end: str, res: int | None
    ) -> dict[str, Any]:
        return remote.lanes(scope, (start, end), res)

    def workspaces(self) -> tuple[Workspace, ...]:
        return tuple(workspaces_hub.view())

    def workspace_save(
        self, id: str, name: str, root: Mapping[str, Any], expect_rev: int | None, actor: Actor
    ) -> Workspace:
        return workspaces_hub.save(id, name, root, expect_rev, actor)

    def workspace_delete(self, id: str, expect_rev: int | None, actor: Actor) -> None:
        workspaces_hub.delete(id, expect_rev, actor)

    def workspace_order(self, ids: Sequence[str], actor: Actor) -> tuple[Workspace, ...]:
        return tuple(workspaces_hub.order(ids, actor))

    settings_file: SettingsFile  # set when the start is over

    def settings(self) -> dict[str, Any]:
        return self.settings_file.values()

    def settings_save(
        self, owner: str, values: Mapping[str, Any], expect_rev: int | None, actor: Actor
    ) -> dict[str, Any]:
        return self.settings_file.save(owner, values, expect_rev, actor)


class RealBackend:
    """Contributor: provides `core.backend` over the agents of this machine."""

    id = "core.backend"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    made: type[AgentsBackend] = AgentsBackend

    def register(self, api: Any) -> None:
        backend = self.made(api.bus)
        api.services.provide("core.backend", backend, version="1.0")

        def ready(booted: Any) -> None:
            backend.card_fields = CardFields(booted.points.items("core.card_fields"))
            backend.settings_file = SettingsFile(booted.paths, booted.config, booted.points)
            Refresher(lambda: backend.card_fields, backend.cards_changed).subscribe(api.bus)
            backend.host_fields = HostFields(booted.points.items("core.host_fields"))
            backend.refs = Refs(booted.points.items("core.refs"))

        api.on_ready(ready)
