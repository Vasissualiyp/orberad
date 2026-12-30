"""Finding an agent of any machine, and asking the node of the machine that holds it: what
every operation of `hosts.route` needs, and what it believes of an answer."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Collection, Mapping
from typing import Any

from agentctl_core import agents
from agentctl_core.agents import records as agent_records
from agentctl_core.hosts import fleet, inventory, node, protocol, webops
from agentctl_core.kernel.errors import Ambiguous, NotFound, Refused
from agentctl_core.model import ids, types
from agentctl_core.model.codec import from_dict
from agentctl_core.model.types import Actor, Agent

TEXT_MAX = 200
KNOWN_S = 60.0  # data this old is good enough to find an agent in
START_TIMEOUT_S = 60.0  # what starts an agent on another machine may take this long


def resolve(text: str, *, max_age: float | None = None, wait: float | None = None) -> Agent:
    """`host/key`, else a key, a sid or a name anywhere in the fleet. Data up to a minute old is
    looked at first; `max_age` sets the only age to accept instead. NotFound comes only from data
    a machine gave for this question; one that gave none within its timeout (or `wait` seconds)
    is `host_down`."""
    text = text.strip()
    if not text or len(text) > TEXT_MAX:
        raise Refused("bad_request", f"name an agent in 1 to {TEXT_MAX} characters")
    host, key = ids.parse_ref(text)
    if host == inventory.own():
        return agents.get(text)
    now, started = agent_records.context().clock.now(), time.monotonic()
    if host is None:
        if len(own := [r for r in agents.list_agents() if r.key == text]) == 1:
            return own[0]  # one of this machine's own keys needs no other machine
        if max_age is None and (found := _find(None, text, max_age=KNOWN_S)):
            return _one(text, found)
    else:
        _askable(inventory.get(host))
        if max_age is None:
            fleet.answers(now - KNOWN_S, host, wait=wait)
            if found := _find(host, key):  # what is known, when the machine does not answer
                return _one(text, found)

    def enough(waiting: Collection[str]) -> bool:
        return any(r.host not in waiting for r in _find(host, key if host else text))

    left = None if wait is None else max(0.0, wait - (time.monotonic() - started))
    since = now - (max_age or 0.0)
    missing = fleet.answers(since, host, wait=left, enough=enough)
    if found := _find(host, key if host else text):
        rec = _one(text, found)
        if max_age is not None and rec.host in missing:
            raise missing[rec.host]  # what is known of it is older than asked for
        return rec
    if not missing:
        raise NotFound(f"no agent {text!r}" + (f" on {host}" if host else ""))
    first = next(iter(missing.values()))
    if host is not None:
        raise first
    others = "; ".join(map(str, missing.values()))
    raise Refused(
        "host_down", f"no agent {text!r} on the machines that answered; {others}", **first.extra
    )


def _askable(conf: inventory.HostConf) -> None:
    """Refuse a machine whose agents cannot be known."""
    if conf.error or conf.mode == "off":
        text = (
            f"{conf.name}: {conf.error}"
            if conf.error
            else f"{conf.name} is switched off in the config"
        )
        status = "config" if conf.error else "off"
        raise Refused("host_down", text, host=conf.name, status=status)


def _find(host: str | None, text: str, *, max_age: float = math.inf) -> list[Agent]:
    """What is known of the key `text` on `host`, or of `text` anywhere."""
    data = fleet.host_data(max_age=max_age)
    if host is None:
        return _named([r for d in data for r in d.records], text)
    return [r for d in data if d.conf.name == host for r in d.records if r.key == text]


def _named(records: list[Agent], text: str) -> list[Agent]:
    folded = text.casefold()
    tiers: tuple[Callable[[Agent], bool], ...] = (
        lambda r: r.key == text,
        lambda r: ids.sid(r.host, r.key) == text,
        lambda r: bool(r.name) and r.name.casefold() == folded,
    )
    return next(([r for r in records if tier(r)] for tier in tiers if any(map(tier, records))), [])


def _one(text: str, found: list[Agent]) -> Agent:
    live = [r for r in found if r.state != "dead"]
    if len(found) == 1 or len(live) == 1:
        return (live or found)[0]
    refs = tuple(sorted(ids.ref(r.host, r.key) for r in found))
    raise Ambiguous(f"{text!r} matches several agents: {', '.join(refs)}", refs)


def elsewhere(host: str | None) -> str | None:
    """The other machine `host` names, or None for this one."""
    if host is None or host == inventory.own():
        return None
    if inventory.get(host).mode == "agentless":
        raise Refused("unsupported", f"{host} is agentless: read and send only")
    return host


def ref_of(rec: Agent) -> str:
    return ids.ref(rec.host, rec.key)


def agentless_conf(rec: Agent) -> inventory.HostConf | None:
    if rec.host == inventory.own():
        return None
    conf = inventory.get(rec.host)
    return conf if conf.mode == "agentless" else None


def not_agentless(rec: Agent) -> Agent:
    if agentless_conf(rec) is not None:
        raise Refused("unsupported", f"{rec.host} is agentless: read and send only")
    return rec


def remote(
    host: str,
    op: str,
    payload: Mapping[str, Any],
    actor: Actor | None,
    answers: tuple[str, str] | None,
    *,
    write: bool = True,
    timeout: float | None = None,
) -> Any:
    """Ask the node of `host`, which applies the rails itself. `answers` is the key of its answer
    and the type under it ("*" after it: a list of them); None gives the whole answer, unchecked.
    A host that failed a moment ago is not waited for again."""
    if (down := fleet.down(host)) is not None:
        raise down
    long = op == "start" or payload.get("action") in ("handoff", "duplicate")
    try:
        result = node.call(
            host,
            op,
            {**payload, "actor": protocol.actor_to(actor)},
            timeout=timeout or (START_TIMEOUT_S if long else node.TIMEOUT_S),
        )
    except Exception as error:
        status = getattr(error, "extra", {}).get("status")
        if isinstance(error, Refused) and status in ("timeout", "unreachable"):
            fleet.failed(host, error)  # polled again, after a back-off: not waited for meanwhile
        elif write:  # the change may have been made
            fleet.touch(host)
        if lacked := _lacked(error, op, payload.get("action")):
            text = f"{host} runs an older actl without {lacked}: update actl on {host}"
            raise Refused("unsupported", text) from None
        raise
    if write:
        fleet.touch(host)
    if answers is None:
        return result
    key, name = answers
    cls = getattr(types, name.rstrip("*"))
    try:
        data = result[key]
        json.dumps(data, ensure_ascii=False).encode()  # lone surrogates cannot be shown
        if name.endswith("*"):
            if not isinstance(data, list):
                raise TypeError("not a list")
            return tuple(from_dict(cls, item) for item in data)
        value = from_dict(cls, data)
        if name == "Agent" and not (value.host == host and ids.valid_key(value.key)):
            raise ValueError("a record of another machine")
    except (KeyError, TypeError, ValueError, RecursionError):
        raise garbled(host) from None
    if write and name == "Agent":
        fleet.remember(value)
    return value


def _lacked(error: Exception, op: str, action: Any) -> str | None:
    """What the node says it does not have, of what this version added to the protocol."""
    said = str(error)
    if op in webops.OPS and said in (f"no node op {op!r}", f"node op {op} comes later"):
        return op
    return action if action == "continue" and said == "unknown action 'continue'" else None


def fields(host: str, data: Any, /, **kinds: type) -> dict[str, Any]:
    """Exactly these fields of an answer, each of its type."""
    if isinstance(data, dict) and all(type(data.get(k)) is kind for k, kind in kinds.items()):
        return {key: data[key] for key in kinds}
    raise garbled(host)


def garbled(host: str) -> Refused:
    text = f"{host} gave an answer that does not fit"
    return Refused("host_down", text, host=host, status="garbled")
