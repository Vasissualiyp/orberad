"""What the fixture answers: cards, hosts, groups and every read of the Backend."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.errors import bad_request as bad
from agentctl_core.kernel.text import strip_ansi
from agentctl_core.model import ids, state
from agentctl_core.model.card import card_of, rank, record_view
from agentctl_core.model.types import (
    Actor,
    Agent,
    Assignment,
    Brief,
    Card,
    Fleet,
    GroupRow,
    HostRef,
    HostRow,
    PaneText,
    Registry,
    TurnPage,
    Workspace,
)
from agentctl_core.web.backend import (
    AgentView,
    DirListing,
    KindInfo,
    ModelInfo,
    OutboxFile,
    StartOptions,
    ToolText,
)
from agentctl_core.web.fixture import clean, data, transcripts
from agentctl_core.web.settingsfile import masked


def api(method: Callable) -> Callable:
    """A Backend method: locked, recorded in `calls`, open to the fault switch, events after."""
    signature = inspect.signature(method)

    @functools.wraps(method)
    def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        given = dict(signature.bind(self, *args, **kwargs).arguments)
        del given["self"]
        try:
            with self.lock:
                self.enter(method.__name__, given)
                return method(self, *args, **kwargs)
        finally:
            self.flush()

    return wrapped


def owner_only(actor: Actor) -> None:
    if actor.role != "owner":
        raise Refused("viewer", "a viewer can only look")


class Views:
    """Mixed into FixtureBackend, which holds the world."""

    def card(self, rec: Agent) -> Card:
        ref = data.ref_of(rec)
        extra = self.card_fields.of(rec)
        card = card_of(rec, host_stale=self._stale(rec.host), extra_x=extra)
        project = next((p.id for p in self.world.projects.values() if ref in p.members), None)
        return replace(card, group_id=self.world.assign.get(ref), project_id=project)

    def _stale(self, host: str) -> bool:
        return not self.host_up[host]

    def _cards(self, all: bool) -> tuple[list[Card], int]:
        cards = [self.card(r) for r in self.world.records.values()]
        shown = cards if all else [c for c in cards if c.main]
        return rank(shown), len(cards) - len(shown)

    def _hosts(self) -> tuple[HostRow, ...]:
        rows = []
        now = self.clock.now()
        for name, (colour, _, _, error) in data.HOSTS.items():
            up = self.host_up[name]
            group, number, kind, mode, interactive = data.BOARD[name]
            counts: dict[str, int] = {}
            for rec in self.world.records.values():
                if rec.host == name and rec.parent is None:
                    word = state.word(rec)
                    counts[word] = counts.get(word, 0) + 1
            rows.append(
                HostRow(
                    name,
                    local=name == data.LOCAL,
                    up=up,
                    stale=not up,
                    error=None if up else error or "host did not answer",
                    age_s=0.0 if up else round(now - self.host_since[name], 1),
                    colour=colour,
                    group=group,
                    number=number,
                    kind=kind,
                    mode=mode,
                    interactive=interactive,
                    version="0.1.0" if mode == "node" else None,
                    counts=counts,
                )
            )
        return self.host_fields.apply(rows, lambda n: HostConf(n, local=n == data.LOCAL))

    def _group_rows(self, cards: Sequence[Card]) -> tuple[GroupRow, ...]:
        rows = []
        for group in sorted(self.world.groups.values(), key=lambda g: (g.order, g.name)):
            counts: dict[str, int] = {}
            live = False
            for card in cards:
                if card.group_id == group.id:
                    counts[card.word] = counts.get(card.word, 0) + 1
                    live = live or card.word != "dead"
            rows.append(
                GroupRow(
                    group.id,
                    group.name,
                    group.colour,
                    data.hex_colour(group.colour),
                    group.order,
                    group.collapsed,
                    group.source,
                    counts,
                    not live,
                    group.description,
                )
            )
        return tuple(rows)

    def gone(self) -> dict[str, str | None]:
        """Removed groups and projects, a merged one with where it went."""
        removed = [*self.removed_groups, *self.removed_projects]
        return {key: self.merged_into.get(key) for key in removed}

    def registry(self) -> Registry:
        assign = {
            ref: Assignment(group, "manual", "set by hand", "", "web")
            for ref, group in self.world.assign.items()
        }
        return Registry(
            rev=self.groups_rev,
            updated_at=self.stamp(),
            groups=tuple(sorted(self.world.groups.values(), key=lambda g: (g.order, g.name))),
            assign=assign,
            projects=tuple(self.world.projects.values()),
            projects_rev=self.projects_rev,
            layout=dict(self.world.layout),
            layout_rev=self.layout_rev,
            gone=self.gone(),
        )

    def all_settings(self) -> dict[str, Any]:
        """As the real backend answers: a set secret only as `true` (settingsfile.masked)."""
        values = {}
        for owner, held in self.world.settings.items():
            shown = masked(held, self.schema_properties(owner) or {})
            if shown:
                values[owner] = shown
        return {"rev": self.settings_rev, "values": values}

    # -- the Backend reads

    @api
    def fleet(self, *, all: bool = False) -> Fleet:
        cards, hidden = self._cards(all)
        return Fleet(
            cards=tuple(cards),
            rev=self.rev,
            epoch=self.epoch,
            ts=self.stamp(),
            all=all,
            hidden_count=hidden,
            dismissed_count=sum(1 for c in cards if c.dismissed),
            hosts=self._hosts(),
            groups=self._group_rows(cards),
            projects=tuple(self.world.projects.values()),
            projects_rev=self.projects_rev,
            layout=dict(self.world.layout),
            layout_rev=self.layout_rev,
        )

    @api
    def agent(self, ref: str) -> AgentView:
        rec = self.find(ref)
        card = self.card(rec)
        blocked = {
            "needs_permission": "permission",
            "waiting_input": "question",
            "limited": "limit",
            "error": "error",
        }.get(rec.state)
        brief = Brief(
            card.ref,
            rec.state,
            card.word,
            rec.state_since,
            task=rec.task,
            last_prompt=rec.last_prompt,
            now=rec.last_output if rec.state == "working" else "",
            blocked_on={"type": blocked, "text": rec.attention} if blocked else None,
        )
        return AgentView(card, redact.value(record_view(rec)), brief)

    @api
    def transcript(
        self,
        ref: str,
        *,
        since: str | None = None,
        before: str | None = None,
        limit: int = 40,
        around: str | None = None,
    ) -> TurnPage:
        rec = self.find(ref)
        mark = f"{self.epoch}{self._resets}.{ids.sid(rec.host, rec.key)}"
        page = transcripts.page(
            self.rows[rec.key],
            mark=mark,
            since=since,
            before=before,
            around=around,
            limit=limit,
            top=self._mod,
        )
        # A prompt on screen is answered against the state it was read in.
        waiting = rec.state == "needs_permission"
        turns = tuple(
            replace(t, expect_since=rec.state_since)
            if waiting and t.marker == "permission_pending"
            else t
            for t in page.turns
        )
        return replace(page, turns=turns, kind=rec.kind, key=rec.key)

    @api
    def tool_output(self, ref: str, tool_ref: str) -> ToolText:
        rec = self.find(ref)
        text = transcripts.full_outputs(rec.key, self.hostile).get(tool_ref)
        if text is None:
            raise NotFound("no such tool output")
        return ToolText(text, len(text.encode()), False)

    @api
    def screen(
        self, ref: str, *, lines: int = 200, ansi: bool = True, fit: tuple[int, int] | None = None
    ) -> PaneText:
        rec = self.find(ref)
        if rec.state == "dead":
            raise NotFound("pane is gone")
        shown = [f"$ {rec.kind}", ""]
        for turn in self.rows[rec.key].turns[-6:]:
            shown += f"{turn.role}> {turn.text}".splitlines()
        shown.append(transcripts.COLOURS if self.hostile else clean.COLOURS)
        shown.append(f"\x1b[32m{rec.state}\x1b[0m")
        if self.hostile and rec.key == data.KEYS["hostile"]:
            shown += [*data.HOSTILE, data.LONG_LINE]
        text = "\n".join(shown[-max(1, min(lines, 5000)) :])
        if not ansi:
            text = strip_ansi(text)
        # The agent with the single question has a terminal attached: it keeps its size.
        attached = fit is not None and rec.key == data.KEYS["question"]
        cols, rows = fit if fit is not None and not attached else (120, 40)
        pane = PaneText(text, cols=cols, rows=rows, ansi=ansi, ts=self.clock.now())
        why = "attached client" if attached else ""
        return replace(pane, fit=fit is not None and not attached, fit_why=why)

    @api
    def start_options(self, *, host: str | None = None, kind: str | None = None) -> StartOptions:
        hosts = tuple(HostRef(n, n == data.LOCAL, c) for n, (c, *_) in data.HOSTS.items())
        kinds = tuple(
            KindInfo(k, label, data.KIND_CAPS[k], k == "claude")
            for k, label in data.KIND_LABELS.items()
        )
        ts = iso(self.clock.now() - 300)
        folders = ("demo-project", "docs")
        return StartOptions(
            hosts,
            kinds,
            recent=tuple(
                {"path": f"{data.SRC}/{p}", "host": data.LOCAL, "ts": ts} for p in folders
            ),
            projects=tuple(
                {"name": p, "host": data.LOCAL, "path": f"{data.SRC}/{p}", "source": "git"}
                for p in folders
            ),
            tmux_sessions=("actl-demo-project", "actl-docs"),
            next_session="actl-new",
            defaults={"kind": kind or "claude", "host": host or data.LOCAL, "cwd": "~"},
        )

    @api
    def complete_dir(self, *, host: str | None, path: str) -> DirListing:
        self.need_host(host or data.LOCAL)
        if not path.startswith(("/", "~")):
            raise bad("path must be an absolute path or start with ~")
        head, _, prefix = path.rpartition("/")
        folder = head or ("/" if path.startswith("/") else path)
        if not head and path.startswith("~"):
            prefix = ""
        real = folder.replace("~", data.HOME, 1).rstrip("/") or "/"
        found = data.DIRS.get(real)
        entries = tuple(n for n in found or () if n.startswith(prefix))
        return DirListing(folder.rstrip("/") + "/", prefix, entries, found is not None)

    @api
    def models(self, *, kind: str, host: str | None = None) -> tuple[ModelInfo, ...]:
        if kind not in data.MODELS:
            raise NotFound(f"no harness {kind!r}")
        return data.MODELS[kind]

    @api
    def hosts(self) -> tuple[HostRow, ...]:
        return self._hosts()

    @api
    def groups(self) -> Registry:
        return self.registry()

    @api
    def outbox(self, ref: str) -> tuple[OutboxFile, ...]:
        rec = self.find(ref)
        files = self.world.outbox.get(data.ref_of(rec), {})
        mtime = parse(rec.state_since)
        return tuple(OutboxFile(name, len(body), mtime) for name, body in sorted(files.items()))

    @api
    def outbox_open(self, ref: str, name: str) -> tuple[Iterator[bytes], int]:
        rec = self.find(ref)
        body = self.world.outbox.get(data.ref_of(rec), {}).get(name)
        if body is None:
            raise NotFound("no such file")
        return iter([body]), len(body)

    @api
    def workspaces(self) -> tuple[Workspace, ...]:
        return tuple(self.world.workspaces.values())  # in their order

    @api
    def settings(self) -> dict[str, Any]:
        return self.all_settings()

    def need_host(self, name: str) -> None:
        if name not in data.HOSTS:
            raise NotFound(f"no host {name!r}")
        if not self.host_up[name]:
            raise Refused("host_down", f"{name} does not answer")
