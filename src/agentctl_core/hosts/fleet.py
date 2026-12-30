"""The agents of every machine at once, from a cache per host that slow hosts fill in their own
time."""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from agentctl_core import __version__, agents
from agentctl_core.agents import records as agent_records
from agentctl_core.hosts import agentless, inventory, node
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids
from agentctl_core.model.card import rank
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import STATES, Agent, Card, Fleet, HostRow

FRESH_S = 5.0  # default max_age
EARLY_S = 1.5  # longest wait for slow hosts in one snapshot
STALE_S = 45.0  # older data is stale
BACKOFF_S = (10.0, 20.0, 40.0, 60.0)
POLL_TIMEOUT_S = 15.0
WORKERS = 8
RECORDS_MAX = 2000
PALETTE = (39, 141, 208, 114, 203, 80, 179, 147, 110, 176)
UNASKED = {"polled_at": 0.0, "asked_at": 0.0}  # in the cache: when the data came and was asked for
CURRENT = ("ok", "local", "unpolled")  # statuses of a host whose data is not known to be old


@dataclass(frozen=True)
class HostData:
    conf: HostConf
    records: tuple[Agent, ...]
    polled_at: float  # clock.now() of the data; 0.0 = never
    status: str  # a host_down status, or "ok", "local", "unpolled"
    error: str | None
    failures: int
    next_try: float  # 0.0 = poll whenever needed
    version: str | None
    bad: int = 0  # records of the last answer that did not decode


_lock = threading.Lock()
# (cache file, touches when started) -> set when that poll is over. Daemon threads, not an
# executor: an executor is joined at exit, so a command would hang on a dead host.
_flights: dict[tuple[str, int], threading.Event] = {}
_over = threading.Condition()  # told whenever a poll is over
_slots = threading.Semaphore(WORKERS)
_rev, _signature, _epoch = 0, "", secrets.token_hex(3)


def host_data(*, max_age: float | None = None, wait: float = EARLY_S) -> tuple[HostData, ...]:
    """Every host of the inventory, in its order. Data older than `max_age` is polled again, and
    the answer waits at most `wait` seconds for that."""
    ctx = agent_records.context()
    now, limit = ctx.clock.now(), FRESH_S if max_age is None else max_age
    confs = inventory.hosts()
    polls = []
    for conf in filter(_polled, confs):
        store = _store(ctx, conf.name)
        data = store.read()
        if now - data.get("polled_at", 0.0) > limit and now >= data.get("next_try", 0.0):
            polls.append(_start(ctx, conf, store, data))
    deadline = time.monotonic() + wait
    for done in polls:
        done.wait(max(0.0, deadline - time.monotonic()))
    now = ctx.clock.now()  # after the wait, so that no answer is from the future
    return tuple(_data(ctx, conf, now) for conf in confs)


def answers(
    since: float,
    host: str | None = None,
    *,
    wait: float | None = None,
    enough: Callable[[Collection[str]], bool] = lambda waiting: False,
) -> dict[str, Refused]:
    """Wait until `host`, else every machine, has given data asked for at `since` (clock.now())
    or later: up to the machine's own timeout, or `wait` seconds. Returns the machines that gave
    none, each with its refusal. After `EARLY_S`, `enough(machines still waited for)` ends it."""
    ctx, started = agent_records.context(), time.monotonic()
    waiting = {c.name: c for c in inventory.hosts() if _polled(c) and host in (None, c.name)}
    missing: dict[str, Refused] = {}
    while waiting:
        spent, polls = time.monotonic() - started, []
        ends = [] if spent >= EARLY_S else [EARLY_S]
        for name, conf in list(waiting.items()):
            store = _store(ctx, name)
            data = store.read()
            limit = conf.timeout if wait is None else min(wait, conf.timeout)
            if data.get("asked_at", 0.0) >= since:
                del waiting[name]
            elif (refusal := down(name)) is not None:
                missing[name] = refusal
                del waiting[name]
            elif spent >= limit:
                text = f"{name} did not answer within {limit:.3g} s"
                missing[name] = Refused("host_down", text, host=name, status="timeout")
                del waiting[name]
            else:
                polls.append(_start(ctx, conf, store, data))
                ends.append(limit)
        if not polls or (spent >= EARLY_S and enough(waiting)):
            break
        with _over:
            _over.wait_for(lambda polls=polls: any(p.is_set() for p in polls), min(ends) - spent)
    return missing


def records(*, max_age: float | None = None, wait: float = EARLY_S) -> list[Agent]:
    """The records of every host, the dead ones included."""
    return [rec for data in host_data(max_age=max_age, wait=wait) for rec in data.records]


def stale(data: HostData, now: float) -> bool:
    return data.status not in CURRENT or (data.status == "ok" and now - data.polled_at > STALE_S)


def touch(host: str) -> None:
    """Something was changed on `host`: the next read polls it again."""
    ctx = agent_records.context()
    if host != ctx.host and ids.valid_host(host):
        _store(ctx, host).update(
            lambda d: {**d, **UNASKED, "next_try": 0.0, "touches": d.get("touches", 0) + 1}
        )


def remember(rec: Agent) -> None:
    """The record a change on another machine left, as that machine answered: readers see it
    before the next poll. An answer that comes late does not undo a newer one."""

    def write(data: dict) -> dict | None:
        old = [r for r in data.get("records", []) if r.get("key") == rec.key]
        if any(r.get("rev", 0) > rec.rev for r in old):
            return None
        rest = [r for r in data.get("records", []) if r.get("key") != rec.key]
        return {**data, "records": [to_dict(rec), *rest], "dump_rev": None}

    _store(agent_records.context(), rec.host).update(write)


def drop(host: str, keys: Collection[str]) -> None:
    """Another machine said that it removed these records."""

    def write(data: dict) -> dict:
        rest = [r for r in data.get("records", []) if r.get("key") not in keys]
        return {**data, "records": rest, "dump_rev": None}

    _store(agent_records.context(), host).update(write)


def failed(host: str, error: Refused) -> None:
    """A call to `host` got no answer: like `touch`, and backed off as after a failed poll."""
    ctx = agent_records.context()
    if host != ctx.host and ids.valid_host(host):
        now = ctx.clock.now()
        _store(ctx, host).update(
            lambda d: _failed(d, host, error, now) | {**UNASKED, "touches": d.get("touches", 0) + 1}
        )


def down(host: str) -> Refused | None:
    """The refusal for a host whose last poll failed and that is not to be asked again yet."""
    ctx = agent_records.context()
    if host == ctx.host or not ids.valid_host(host):
        return None
    data = _store(ctx, host).read()
    status = data.get("status", "ok")
    if status == "ok" or ctx.clock.now() >= data.get("next_try", 0.0):
        return None
    return Refused("host_down", data.get("error") or f"{host} is down", host=host, status=status)


def forget() -> None:
    """Drop what this process remembers (tests)."""
    global _rev, _signature, _epoch
    with _lock:
        _flights.clear()
        _rev, _signature, _epoch = 0, "", secrets.token_hex(3)


def snapshot(*, all: bool = False, max_age: float | None = None, wait: float = EARLY_S) -> Fleet:
    global _rev, _signature
    data = host_data(max_age=max_age, wait=wait)
    now = agent_records.context().clock.now()
    cards = rank(
        replace(agent_records.card(r), host_stale=stale(d, now)) for d in data for r in d.records
    )
    rows = tuple(_row(index, d, cards, now) for index, d in enumerate(data))
    # ages are left out: time passing alone is not a change
    content = json.dumps(to_dict([cards, [replace(r, age_s=None) for r in rows]]), sort_keys=True)
    signature = hashlib.sha1(content.encode(), usedforsecurity=False).hexdigest()
    with _lock:
        if signature != _signature:
            _rev, _signature = _rev + 1, signature
        rev, epoch = _rev, _epoch
    shown = tuple(card for card in cards if all or card.main)
    hidden = len(cards) - len(shown)
    return Fleet(shown, rev=rev, epoch=epoch, ts=iso(now), all=all, hidden_count=hidden, hosts=rows)


def _row(index: int, data: HostData, cards: Sequence[Card], now: float) -> HostRow:
    conf, counts = data.conf, {}
    for card in cards:
        if card.main and card.host == conf.name:
            counts[card.word] = counts.get(card.word, 0) + 1
    return HostRow(
        conf.name,
        local=conf.local,
        up=data.status in CURRENT,
        stale=stale(data, now),
        error=data.error,
        age_s=round(now - data.polled_at, 1) if data.polled_at else None,
        colour=PALETTE[index % len(PALETTE)] if conf.colour is None else conf.colour,
        group=conf.group,
        number=conf.number,
        kind=conf.kind,
        mode=conf.mode,
        interactive=conf.interactive,
        tmux=conf.tmux,
        version=data.version,
        counts=counts,
        x={"status": data.status, **({"bad": data.bad} if data.bad else {})},
    )


def interface_of(host: str) -> str | None:
    """The interface version `host` reported at its last poll; None when it never said."""
    found = _store(agent_records.context(), host).read().get("interface")
    return found if isinstance(found, str) else None


def _polled(conf: HostConf) -> bool:
    return not conf.local and conf.tmux and not conf.error and conf.mode != "off"


def _store(ctx: agent_records.Context, host: str) -> JsonStore:
    return JsonStore(ctx.paths.cache_dir / "fleet" / f"{host}.json", clock=ctx.clock)


def _data(ctx: agent_records.Context, conf: HostConf, now: float) -> HostData:
    if conf.local:
        return HostData(conf, tuple(agents.list_agents()), now, "local", None, 0, 0.0, __version__)
    if not _polled(conf):
        status = "config" if conf.error else "off" if conf.mode == "off" else "unpolled"
        return HostData(conf, (), 0.0, status, conf.error, 0, 0.0, None)
    data = _store(ctx, conf.name).read()
    return HostData(
        conf,
        _decode(data.get("records", []), conf.name)[0],
        data.get("polled_at", 0.0),
        data.get("status", "timeout"),
        data.get("error") if "status" in data else "has not answered yet",
        data.get("failures", 0),
        data.get("next_try", 0.0),
        data.get("version"),
        data.get("bad", 0),
    )


def _decode(items: Sequence[Any], host: str) -> tuple[tuple[Agent, ...], int]:
    """The usable records among what a host answered, and how many were not: an answer is data
    from another machine, so nothing in it is taken on trust."""
    found: dict[str, Agent] = {}
    bad = 0
    for item in items[:RECORDS_MAX]:
        try:
            json.dumps(item, ensure_ascii=False).encode()  # lone surrogates cannot be shown
            rec = from_dict(Agent, item)
        except (ValueError, TypeError, RecursionError):
            bad += 1
            continue
        if rec.host != host:
            continue
        if not ids.valid_key(rec.key) or rec.state not in STATES or rec.key in found:
            bad += 1
            continue
        found[rec.key] = rec
    return tuple(found.values()), bad


def _start(
    ctx: agent_records.Context, conf: HostConf, store: JsonStore, data: Mapping[str, Any]
) -> threading.Event:
    """The poll of this host that is under way, or a new one."""
    key = (str(store.path), data.get("touches", 0))
    with _lock:
        if (done := _flights.get(key)) is not None:
            return done
        done = _flights[key] = threading.Event()

    def run() -> None:
        try:
            with _slots:
                _poll(ctx, conf, store, data)
        except Exception as error:  # nobody waits for this thread's traceback
            log.get("fleet").warning("poll of %s: %s", conf.name, error)
        finally:
            with _lock:
                _flights.pop(key, None)
            done.set()
            with _over:
                _over.notify_all()

    threading.Thread(target=run, name=f"poll-{conf.name}", daemon=True).start()
    return done


def _poll(
    ctx: agent_records.Context, conf: HostConf, store: JsonStore, before: Mapping[str, Any]
) -> None:
    touches, asked = before.get("touches", 0), ctx.clock.now()
    try:
        change, failure = _ask(conf, before), None
    except Exception as error:  # whatever an answer does to us, the host is what failed
        change, failure = {}, error
    now = ctx.clock.now()

    def write(data: dict) -> dict | None:
        if data.get("touches", 0) != touches:
            return None  # asked before a change on that host: the answer may predate it
        if failure is None:
            good = {"status": "ok", "error": None, "failures": 0, "next_try": 0.0}
            times = {"polled_at": now, "asked_at": asked}
            return {**data, "host": conf.name, **change, **good, **times}
        return _failed(data, conf.name, failure, now)

    store.update(write)


def _failed(data: dict, host: str, failure: BaseException, now: float) -> dict:
    failures = data.get("failures", 0) + 1
    return {
        **data,
        "host": host,
        "status": getattr(failure, "extra", {}).get("status", "unreachable"),
        "error": str(failure) if isinstance(failure, ActlError) else type(failure).__name__,
        "failures": failures,
        "next_try": now + BACKOFF_S[min(failures, len(BACKOFF_S)) - 1],
    }


def misnamed(host: str, said: Any) -> None:
    """Refuse the answer of a machine that calls itself by another name: its records would all
    be dropped as another machine's, and every operation on them refused."""
    if isinstance(said, str) and said != host:
        text = (
            f"{host} calls itself {said[:40]!r}: set its host name to {host} "
            "(ACTL_HOST_NAME or [instance] host_name there)"
        )
        raise Refused("host_down", text, host=host, status="garbled")


def _ask(conf: HostConf, before: Mapping[str, Any]) -> dict[str, Any]:
    """What to change in the cache after asking the host; {} when it says nothing is new."""
    if conf.mode == "agentless":
        since = {r.get("key"): r.get("state_since") for r in before.get("records", [])}
        panes = [  # a pane seen before has been there since then, not since this poll
            replace(p, state_since=since.get(p.key) or p.state_since) for p in agentless.panes(conf)
        ]
        return {"records": to_dict(panes), "bad": 0, "dump_rev": None}
    have = before.get("dump_rev")  # "rev" is the store's own write count
    payload = {"dead": True, **({"have": have} if have else {})}
    result = node.call(conf.name, "dump", payload, timeout=POLL_TIMEOUT_S)
    misnamed(conf.name, result.get("host"))
    version, interface = result.get("version"), result.get("interface")
    shown = {
        "version": version if isinstance(version, str) and len(version) <= 40 else None,
        "interface": interface if isinstance(interface, str) and len(interface) <= 20 else None,
    }
    if have and result.get("same") is True:
        return shown
    if not isinstance(items := result.get("records"), list):
        text = f"{conf.name} gave an answer without records"
        raise Refused("host_down", text, host=conf.name, status="garbled")
    found, bad = _decode(items, conf.name)
    rev = result.get("rev")
    return {
        "records": to_dict(found),
        "bad": bad,
        "dump_rev": rev[:64] if isinstance(rev, str) else None,
        **shown,
    }
