"""The process-wide context of the agent operations, and reading and annotating records."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agentctl_core.agents.resolve import resolve
from agentctl_core.harness import registry
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model import ids, state
from agentctl_core.model.card import card_of, rank
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import MARK_STATES, Actor, Agent, Card, Mark
from agentctl_core.tmux.panes import PaneInfo
from agentctl_core.tmux.server import TmuxServer, default_server, server_for

__all__ = ["Context", "cards", "context", "get", "list_agents", "set_user_fields", "use"]

MAX_TAGS = 20
MAX_TAG = 40
MAX_LABEL = 80
MAX_NAME = 40
# field -> rails action that guards writing it
FIELD_ACTIONS = {
    "pinned": "pin",
    "tags": "label",
    "label": "label",
    "seen_at": "seen",
    "mark": "mark",
    "name": "name",
    "dismissed": "dismiss",
}


@dataclass
class Context:
    paths: Paths
    config: configuration.Config
    host: str
    store: RecordStore
    journal: Journal
    clock: Clock
    tmux: Callable[[], TmuxServer]


_current: Context | None = None
_built: Context | None = None  # the one made from the environment, as opposed to one given to use()


def context() -> Context:
    """The context built from the environment on first use."""
    global _current, _built  # noqa: PLW0603 - one context per process, replaced only through use()
    if _current is None:
        _current = _built = _from_env()
    return _current


def forget() -> None:
    """Drop the context that was built from the environment, so that the next use reads it again
    (test isolation); one given to use() stays."""
    global _current, _built  # noqa: PLW0603
    if _current is _built:
        _current = None
    _built = None


def use(ctx: Context) -> Callable[[], None]:
    """Replace the context (tests, servers); returns a callable that restores the previous one."""
    global _current  # noqa: PLW0603
    previous = _current
    _current = ctx

    def restore() -> None:
        global _current  # noqa: PLW0603
        _current = previous

    return restore


def _from_env() -> Context:
    paths = Paths.from_env()
    paths.ensure()
    config = configuration.load(paths)
    host = ids.own_host(config)
    clock = SystemClock()
    journal = Journal(paths.journal_dir, clock=clock)
    store = RecordStore(paths, host=host, journal=journal, clock=clock)
    return Context(
        paths, config, host, store, journal, clock, lambda: default_server(paths, config)
    )


def fetch(ref: str | Agent) -> Agent:
    """The record as it is now. A record handed in by a caller is read again, never trusted."""
    ctx = context()
    if not isinstance(ref, Agent):
        return resolve(ref, ctx.store.all(), host=ctx.host)
    if ref.host != ctx.host:
        raise Refused("unsupported", "other machines are planned")
    rec = ctx.store.get(ref.key)
    if rec is None:
        raise NotFound(f"no agent {ref.key}")
    return rec


def server_of(rec: Agent) -> TmuxServer:
    """The tmux server the record's pane lives on."""
    default = context().tmux()
    if rec.tmux is None or Path(rec.tmux.socket) == Path(default.socket):
        return default
    return server_for(rec)


def pane_of(server: TmuxServer, rec: Agent) -> PaneInfo | None:
    """The record's own pane, or None when it is gone.

    Pane ids start again from %0 when a tmux server restarts, so a pane with the right id on
    a different server process belongs to someone else.
    """
    loc = rec.tmux
    if loc is None or not loc.pane_id:
        return None
    pane = server.pane(loc.pane_id)
    if pane is None or (loc.server_pid and pane.server_pid != loc.server_pid):
        return None
    return pane


def list_agents(*, include_dead: bool = True) -> list[Agent]:
    from agentctl_core.agents import watch  # watch imports this module

    watch.maybe_sweep()
    return [r for r in context().store.all() if include_dead or r.state != "dead"]


def card(rec: Agent, *, extra_x: Mapping[str, Any] | None = None) -> Card:
    """The record's card, with the name it is shown by."""
    from agentctl_core.agents import names  # names imports this module

    name, derived = names.display(rec)
    card = card_of(rec, extra_x=extra_x)
    if card.resumable and not _resumes(rec.kind):  # only a harness that resumes can revive it
        card = replace(card, resumable=False)
    return replace(card, name=name, name_derived=derived)


def _resumes(kind: str) -> bool:
    try:
        return "resume" in registry.get(kind).caps
    except NotFound:
        return False


def cards(*, include_dead: bool = True) -> list[Card]:
    return rank(card(r) for r in list_agents(include_dead=include_dead))


def get(ref: str) -> Agent:
    return fetch(ref)


def set_user_fields(ref: str | Agent, fields: Mapping[str, Any], *, actor: Actor) -> Agent:
    """Change what belongs to the person: pinned, tags, label, seen_at, mark, name, dismissed."""
    from agentctl_core.agents import rails  # rails imports this module

    unknown = sorted(set(fields) - set(FIELD_ACTIONS))
    if unknown:
        raise Refused("bad_request", f"not a user field: {', '.join(unknown)}")
    rec = fetch(ref)
    for name in fields:
        rails.check(actor, FIELD_ACTIONS[name], rec)
    if not fields:
        rails.check(actor, "read", rec)
        return rec
    values = {name: _value(name, value, rec) for name, value in fields.items()}
    if "name" in values:  # first: a refused name writes nothing
        from agentctl_core.agents import names

        rec = names.rename(rec, values.pop("name"), actor=actor)
        if not values:
            return rec
    if "dismissed" in values:  # stored as the state it was dismissed in
        values["dismissed_since"] = values.pop("dismissed")
    return context().store.set_fields(rec.key, values, source=actor.surface)


def _bad(name: str, expected: str) -> Refused:
    return Refused("bad_request", f"{name} must be {expected}")


def _value(name: str, value: Any, rec: Agent) -> Any:
    if name == "pinned":
        if not isinstance(value, bool):
            raise _bad(name, "true or false")
        return value
    if name == "tags":
        if (
            not isinstance(value, (list, tuple))
            or len(value) > MAX_TAGS
            or not all(isinstance(t, str) and len(t) <= MAX_TAG for t in value)
        ):
            raise _bad(name, f"at most {MAX_TAGS} texts of at most {MAX_TAG} characters")
        return tuple(value)
    if name in {"label", "name"}:
        limit = MAX_LABEL if name == "label" else MAX_NAME
        if value is not None and not (isinstance(value, str) and len(value) <= limit):
            raise _bad(name, f"a text of at most {limit} characters, or nothing")
        return value
    if name == "dismissed":
        return _dismissal(value, rec)
    now = iso(clock=context().clock)
    if name == "seen_at":
        if value is not None and value is not True:
            raise _bad(name, "true or nothing")
        return now if value else None
    if value is None:
        return None
    if value not in MARK_STATES:
        raise _bad(name, f"one of {', '.join(MARK_STATES)}, or nothing")
    return Mark(state=value, at=now, base_state=rec.state, base_since=rec.state_since)


def _dismissal(value: Any, rec: Agent) -> str | None:
    if value is not None and value is not True:
        raise _bad("dismissed", "true or nothing")
    if value and state.word(rec) in state.ACTIVE:
        raise Refused("busy", "an active agent cannot be dismissed")
    return rec.state_since if value else None
