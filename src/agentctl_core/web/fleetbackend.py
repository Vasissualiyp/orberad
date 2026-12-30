"""The backend over the agents of every machine. Agents of this machine are handled by
`AgentsBackend`; those of other machines through `hosts.route`; groups through `groups`."""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core import groups
from agentctl_core.agents import records
from agentctl_core.groups import lineage
from agentctl_core.groups.contrib import whole_rows
from agentctl_core.hosts import fleet as hosts_fleet
from agentctl_core.hosts import inventory, route
from agentctl_core.hosts.reach import garbled
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model import types as t
from agentctl_core.model.card import record_view
from agentctl_core.model.codec import to_dict
from agentctl_core.web import remote
from agentctl_core.web.backend import AgentView, ToolText
from agentctl_core.web.hostfields import local_conf
from agentctl_core.web.realbackend import AgentsBackend, RealBackend
from agentctl_core.web.remote import WEB

RECENT_S = 1.0  # how long the records of every machine are reused between calls


def _live_masters(view: t.Fleet) -> tuple[t.Project, ...]:
    """The projects, without a master that is dead or gone from a machine that answered."""
    cards = {card.ref: card for card in view.cards}
    answered = {row.name for row in whole_rows(view.hosts) if row.up and not row.stale}

    def lost(ref: str) -> bool:
        card = cards.get(ref)
        return card.state == "dead" if card else ids.parse_ref(ref)[0] in answered

    return tuple(
        replace(p, master=None) if p.master and lost(p.master) else p for p in view.projects
    )


class FleetBackend(AgentsBackend):
    """`core.backend` over every machine."""

    def __init__(self, bus: Any) -> None:
        super().__init__(bus)
        self._state = threading.Lock()  # guards what follows
        self._asked = self._applied = 0  # fleet calls started; the newest one remembered
        self._content: Any = None
        self._revision = 0
        self._places: dict[str, tuple[str | None, str | None]] | None = None
        self._up: dict[str, bool] = {}  # remote host -> whether it was up
        self._remote: dict[str, t.Agent] | None = None  # remote records as last seen
        self._cache: tuple[float, dict[str, t.Agent]] | None = None
        self._turns = remote.Turns()

    def _rec(self, ref: str) -> t.Agent:
        return route.resolve(ref)

    def _full(self, rec: t.Agent) -> str:
        return ids.ref(rec.host, rec.key)

    def _mine(self, rec: t.Agent) -> bool:
        return rec.host == records.context().host

    def _recent(self, *, fresh: bool = False) -> dict[str, t.Agent]:
        now = records.context().clock.monotonic()
        cached = self._cache
        if fresh or cached is None or now - cached[0] >= RECENT_S:
            # what fleet() last read: polling is its business, not every reader's
            known = hosts_fleet.records(max_age=math.inf, wait=0.0)
            found = {self._full(r): r for r in known}
            cached = self._cache = (now, found)
        return cached[1]

    def _placed(self, card: t.Card) -> t.Card:
        if self._places is None:  # groups changed since the fleet was last read
            self.fleet(all=True)
        found = (self._places or {}).get(card.ref)
        return card if found is None else replace(card, group_id=found[0], project_id=found[1])

    def _regrouped(self) -> None:
        with self._state:
            self._places, self._applied = None, self._asked  # a read under way is out of date

    def _event(self, name: str, data: Mapping[str, Any], scope: str | None = None) -> t.Event:
        return t.Event(name, dict(data), scope, iso(self.now()), "web")

    def _changed(self, rec: t.Agent, after: t.Agent | None = None, **more: Any) -> None:
        """Tell the streams of a remote agent; its journal belongs to its own machine. What the
        change left (`after`, or `removed=True`) is remembered, so the next fleet read does not
        tell of it again."""
        if self._mine(rec):
            return
        full = self._full(rec)
        with self._state:
            if self._remote is not None and more.get("removed"):
                self._remote.pop(full, None)
            elif self._remote is not None and after is not None:
                self._remote[full] = after
        self._cache = None
        data = {"key": rec.key, "host": rec.host, "remote": True, **more}
        self._bus.publish(self._event("agent.changed", data, full))

    def _host_events(self, rows: Sequence[t.HostRow]) -> list[t.Event]:
        """One event per remote machine that went down or came back; call while locked."""
        events = []
        for row in rows:
            status = row.x.get("status")
            # not answered yet: that is neither up nor down
            unasked = row.age_s is None and row.error == "has not answered yet"
            if row.local or unasked:
                continue
            if self._up.get(row.name, row.up) != row.up:
                data = {"host": row.name, "status": status, "error": row.error}
                events.append(self._event("host.up" if row.up else "host.down", data))
            self._up[row.name] = row.up
        return events

    def _remote_changes(
        self, recent: Mapping[str, t.Agent]
    ) -> list[tuple[t.Agent, dict[str, Any]]]:
        """The remote agents that are new, changed or gone since the last call, while locked."""
        now = {ref: r for ref, r in recent.items() if not self._mine(r)}
        old, self._remote = self._remote, now
        if old is None:
            return []
        changed = [(r, {}) for ref, r in now.items() if ref not in old or old[ref].rev != r.rev]
        return changed + [(r, {"removed": True}) for ref, r in old.items() if ref not in now]

    # -- reading ---------------------------------------------------------------------------------

    def fleet(self, *, all: bool = False) -> t.Fleet:
        with self._state:
            self._asked += 1
            turn = self._asked
        snap = hosts_fleet.snapshot(all=True)
        found = self._recent(fresh=True)
        cards = tuple(
            replace(c, x={**c.x, **self.card_fields.of(found[c.ref])}) if c.ref in found else c
            for c in snap.cards
        )
        view = groups.annotate(replace(snap, cards=cards), groups.view())
        rows = self.host_fields.apply(view.hosts, local_conf)
        view = replace(view, projects=_live_masters(view), hosts=rows)
        hosts = [replace(row, age_s=None) for row in view.hosts]
        grouping = [view.groups, view.projects, view.layout]
        revisions = [view.layout_rev, view.projects_rev, view.groups_stale]
        content = to_dict([view.cards, hosts, *grouping, *revisions])
        events: list[t.Event] = []
        changes: list[tuple[t.Agent, dict[str, Any]]] = []
        with self._state:
            if turn > self._applied:  # a slower, older read must not undo a newer one
                self._applied = turn
                events, changes = self._host_events(view.hosts), self._remote_changes(found)
                self._places = {c.ref: (c.group_id, c.project_id) for c in view.cards}
                if content != self._content:
                    self._content, self._revision = content, self._revision + 1
            rev = self._revision
        for event in events:
            records.context().journal.append(event)
        for rec, more in changes:
            self._changed(rec, **more)
        shown = tuple(c for c in view.cards if all or c.main)
        return replace(
            view,
            cards=shown,
            rev=rev,
            epoch=self.epoch,
            ts=iso(self.now()),
            all=all,
            hidden_count=len(view.cards) - len(shown),
            dismissed_count=sum(1 for c in view.cards if c.dismissed),
        )

    def hosts(self) -> tuple[t.HostRow, ...]:
        return self.fleet(all=True).hosts

    def groups(self) -> t.Registry:
        return groups.view()

    def agent(self, ref: str) -> AgentView:
        rec = self._rec(ref)
        if self._mine(rec):
            view = super().agent(self._full(rec))
            return replace(view, card=self._placed(view.card))
        return AgentView(self._placed(self._card(rec)), redact.value(record_view(rec)))

    def transcript(
        self,
        ref: str,
        *,
        since: str | None = None,
        before: str | None = None,
        limit: int = 40,
        around: str | None = None,
    ) -> t.TurnPage:
        polled = since is not None and before is None and around is None
        if not polled:
            rec = self._rec(ref)
        elif (rec := self._recent().get(ref)) is None:  # asked again at every poll of a stream
            quick = {"max_age": hosts_fleet.FRESH_S, "wait": hosts_fleet.EARLY_S}
            rec = route.resolve(ref, **quick)
        full = self._full(rec)
        where: dict[str, Any] = {"since": since, "before": before, "limit": limit, "around": around}
        if self._mine(rec):
            return super().transcript(full, **where)
        if not polled:
            return route.transcript(full, actor=WEB, **where)
        return self._turns.poll(rec, full, since, where)

    def tool_output(self, ref: str, tool_ref: str) -> ToolText:
        rec = self._rec(ref)
        if self._mine(rec):
            return super().tool_output(self._full(rec), tool_ref)
        output = route.tool_output(self._full(rec), tool_ref, actor=WEB)
        try:
            return ToolText(**output)
        except TypeError:
            raise garbled(rec.host) from None

    def screen(
        self, ref: str, *, lines: int = 200, ansi: bool = True, fit: tuple[int, int] | None = None
    ) -> t.PaneText:
        rec = self._rec(ref)
        if self._mine(rec):
            return super().screen(self._full(rec), lines=lines, ansi=ansi, fit=fit)
        return route.peek(self._full(rec), actor=WEB, lines=lines, ansi=ansi, fit=fit)

    def start_options(self, *, host: str | None = None, kind: str | None = None) -> t.StartOptions:
        options = route.start_options(host, kind=kind)  # the route checks no role: ours did
        hosts = tuple(
            t.HostRef(c.name, local=c.local, colour=c.colour)
            for c in inventory.hosts()
            if c.local or (c.mode == "node" and not c.error)
        )
        return replace(options, hosts=hosts)

    def complete_dir(self, *, host: str | None, path: str) -> t.DirListing:
        return route.complete_dir(host, path)  # an owner's route (contract 13)

    def models(self, *, kind: str, host: str | None = None) -> tuple[t.ModelInfo, ...]:
        return route.models(kind, host=host)

    def sessions(
        self,
        *,
        host: str | None = None,
        kind: str | None = None,
        cwd: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> t.SessionList:
        return route.sessions(host=host, kind=kind, cwd=cwd, query=query, limit=limit)

    def search(self, query: str, *, scope: str | None = None, limit: int = 50) -> t.SearchResult:
        if scope is None:
            return route.search(query, limit=limit)
        if scope.startswith("host:"):
            return route.search(query, hosts=[scope.removeprefix("host:")], limit=limit)
        if not scope.startswith("group:"):
            return route.search(query, refs=[self._full(self._rec(scope))], limit=limit)
        wanted = scope.removeprefix("group:")
        refs = [c.ref for c in self.fleet(all=True).cards if c.group_id == wanted]
        return route.search(query, refs=refs, limit=limit) if refs else t.SearchResult()

    def outbox(self, ref: str) -> tuple[t.OutboxFile, ...]:
        return route.outbox_list(ref)

    def outbox_open(self, ref: str, name: str) -> tuple[Iterator[bytes], int]:
        rec = self._rec(ref)
        if self._mine(rec):
            return super().outbox_open(self._full(rec), name)
        data = route.outbox_open(self._full(rec), name)
        return iter([data]), len(data)

    def features(self) -> dict[str, bool]:
        return {**super().features(), "groups": True, "hosts": True, "mcp": True}

    # -- acting ----------------------------------------------------------------------------------

    def start(self, spec: t.StartSpec) -> t.Card:
        result = groups.start(spec)
        self._regrouped()
        card = self._card(result.agent)
        x = {**card.x, "join_error": result.join_error} if result.join_error else card.x
        self._changed(result.agent, result.agent)
        return replace(card, group_id=result.group, project_id=result.project, x=x)

    def group_op(
        self, op: str, args: Mapping[str, Any], actor: t.Actor, expect_rev: int | None
    ) -> t.Registry:
        if {"op", "actor", "expect_rev"} & set(args):  # they would pass for the call's own
            raise Refused("bad_request", f"group {op} does not take these arguments")
        reg = groups.apply(op, actor, expect_rev, **dict(args))
        self._regrouped()
        revisions = {"rev": reg.rev, "projects_rev": reg.projects_rev, "layout_rev": reg.layout_rev}
        self._bus.publish(self._event("group.changed", {"op": op, **revisions}))
        return reg

    def act(self, ref: str, action: str, args: Mapping[str, Any], actor: t.Actor) -> dict[str, Any]:
        rec = self._rec(ref)
        if self._mine(rec):
            out = super().act(self._full(rec), action, args, actor)
        else:
            refs: dict[str, list[str]] = {}
            typed = None
            if action == "send" and isinstance(args.get("text"), str):
                # here, where the plugins are: the other machine is given the whole message
                text, refs = self._expanded(args["text"], actor, rec)
                typed = args["text"] if text != args["text"] else None
                args = {**args, "text": text}
            out, after = remote.act(self._card, rec, action, args, actor, typed=typed)
            if refs:
                out["refs"] = refs
            self._changed(rec, after)
        out["card"] = self._placed(out["card"])
        return out

    # -- an agent's life ------------------------------------------------------------------------

    def handoff_preview(self, ref: str, spec: t.HandoffSpec, actor: t.Actor) -> t.HandoffPreview:
        return route.handoff_preview(self._full(self._rec(ref)), spec, actor=actor)

    def handoff(self, ref: str, spec: t.HandoffSpec, actor: t.Actor) -> dict[str, Any]:
        rec = self._rec(ref)
        new = lineage.handoff(self._full(rec), spec, actor=actor)
        self._regrouped()
        self._changed(rec)
        try:
            source = self._card(route.get(self._full(rec), max_age=0))
        except Refused as error:
            if error.code != "host_down":
                raise
            source = replace(self._card(rec), host_stale=True)  # the handoff itself was done
        return {"card": self._placed(self._card(new)), "from": self._placed(source)}

    def duplicate(self, ref: str, spec: t.DuplicateSpec, actor: t.Actor) -> t.Card:
        rec = self._rec(ref)
        new = lineage.duplicate(self._full(rec), spec, actor=actor)
        self._regrouped()
        self._changed(rec)
        return self._placed(self._card(new))

    def delete(self, ref: str, expect_since: str | None, actor: t.Actor) -> str:
        rec = self._rec(ref)
        gone = lineage.delete(self._full(rec), actor=actor, expect_since=expect_since)
        self._regrouped()
        self._changed(rec, removed=True)
        return gone

    def delete_dead(
        self, refs: Sequence[str], actor: t.Actor, *, dry_run: bool = False
    ) -> tuple[t.DeleteResult, ...]:
        known = self._recent(fresh=True)  # before they are gone: whom to tell of
        results = lineage.delete_dead(refs, actor=actor, dry_run=dry_run)
        if not dry_run:
            self._regrouped()
            for result in results:
                if result.deleted and result.ref in known:
                    self._changed(known[result.ref], removed=True)
        return results

    def revive(self, ref: str, expect_since: str | None, actor: t.Actor) -> t.Card:
        rec = self._rec(ref)
        back = route.revive(self._full(rec), actor=actor, expect_since=expect_since)
        self._changed(rec, back)
        return self._placed(self._card(back))

    def upload(  # noqa: PLR0917 - the frozen signature
        self,
        ref: str,
        name: str,
        chunks: Iterator[bytes],
        length: int,
        batch: str | None,
        actor: t.Actor,
    ) -> t.Upload:
        rec = self._rec(ref)
        if self._mine(rec):
            return super().upload(self._full(rec), name, chunks, length, batch, actor)
        data = remote.whole(chunks, length)
        upload = route.upload(self._full(rec), name, data, batch=batch, actor=actor)
        self._changed(rec)
        return upload


class RealFleetBackend(RealBackend):
    """Contributor: provides `core.backend` over the agents of every machine."""

    made = FleetBackend
