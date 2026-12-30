"""Where the registry lives. On the hub it is the store; elsewhere it is read from the hub and
cached, and while the hub is away moves of agents are kept and sent when it is back.

A machine that is not the hub resolves the agents an operation names itself and sends them as
`host/key`, with what it knows of them (`known`): the hub may not be able to ask that machine."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentctl_core.agents import records
from agentctl_core.groups import ops, rules, store
from agentctl_core.hosts import node
from agentctl_core.hosts.protocol import actor_from, actor_to
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Actor
from agentctl_core.model import ids
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Registry

FETCH_TIMEOUT_S = 4.0
WRITE_TIMEOUT_S = 8.0
CACHE_TTL_S = 30.0
RETRY_AFTER_FAIL_S = 30.0
QUEUE_MAX = 1000
QUEUE = "groups-pending.jsonl"
CLAIM = "groups-pending.claim"
CACHE = "groups-cache.json"
AHEAD_MAX_S = 300.0
KNOWN_MAX = 300
PATH_MAX = 400
# the arguments that name agents, per operation
AGENT_ARGS = {"set": ("ids",), "project": ("members", "master")}

_warned: set[str] = set()  # bad values of fleet.hub already journaled


def hub() -> str:
    ctx = records.context()
    name = ctx.config.get("fleet.hub")
    if not name:
        return ctx.host
    if isinstance(name, str) and ids.valid_host(name):
        return name
    if repr(name) not in _warned:
        _warned.add(repr(name))
        store.journal("group.hub_config", {"error": f"fleet.hub is not a host name: {name!r}"})
    return ctx.host


def _is_hub() -> bool:
    return hub() == records.context().host


def _now() -> float:
    return records.context().clock.now()


def _cache() -> JsonStore:
    ctx = records.context()
    return JsonStore(ctx.paths.cache_dir / CACHE, clock=ctx.clock)


def _cached(data: Mapping[str, Any]) -> ops.State:
    try:
        registry = from_dict(Registry, _without_gone(data["registry"]))
    except (KeyError, ValueError, TypeError):
        registry = ops.empty().registry
    gone = data.get("gone") or {}
    return ops.State(replace(registry, gone=dict(gone)), gone)


def _without_gone(raw: Any) -> Any:
    """`gone` is taken from the answer's own checked field, never from the registry's copy."""
    return {k: v for k, v in raw.items() if k != "gone"} if isinstance(raw, dict) else raw


def _keep(answer: Mapping[str, Any]) -> Registry:
    """Cache what the hub answered. It cannot run anything here, but it can send odd ids."""
    registry = from_dict(Registry, _without_gone(answer["registry"]))
    gone = answer.get("gone") if isinstance(answer.get("gone"), dict) else {}
    gone = {
        k: v for k, v in gone.items() if isinstance(k, str) and isinstance(v, (str, type(None)))
    }
    copy = {"registry": answer["registry"], "gone": gone, "fetched_at": _now(), "failed_at": 0}
    _cache().write(copy)
    return replace(registry, gone=gone)


def _mark(**fields: float) -> None:
    _cache().update(lambda data: data | fields)


def _failed_lately(data: Mapping[str, Any]) -> bool:
    return _now() - data.get("failed_at", 0) <= RETRY_AFTER_FAIL_S


def view() -> Registry:
    if _is_hub():
        return store.view_local()
    if pending() and not _failed_lately(_cache().read()):
        replay()
    data = _cache().read()
    if "registry" in data and _now() - data.get("fetched_at", 0) <= CACHE_TTL_S:
        return _cached(data).registry
    if not _failed_lately(data):
        try:
            return _keep(node.call(hub(), "groups.view", {}, timeout=FETCH_TIMEOUT_S))
        except (ActlError, KeyError, ValueError, TypeError):
            _mark(failed_at=_now())
    return replace(_cached(data).registry, stale=True)


def apply(op: str, actor: Actor, expect_rev: int | None, **args: Any) -> Registry:
    return _apply(op, actor, expect_rev, args)


def apply_after(op: str, actor: Actor, args: Mapping[str, Any], *, look_up: bool) -> Registry:
    """The group effect of an operation that has happened already: `look_up=False` sends refs
    as they are (deleted agents have no record to find), and a hub that failed within 30 s is
    not waited for (`set` is kept for it, anything else refused at once)."""
    return _apply(op, actor, None, args, look_up=look_up, wait=False)


def _apply(
    op: str,
    actor: Actor,
    expect_rev: int | None,
    args: Mapping[str, Any],
    *,
    look_up: bool = True,
    wait: bool = True,
) -> Registry:
    if _is_hub():
        return store.apply_local(op, actor, expect_rev, dict(args))
    if actor.role != "owner":
        raise Refused("viewer", "a viewer cannot change groups")
    if pending() and not _failed_lately(_cache().read()):
        replay()
    args, known = _resolved(op, args) if look_up else (dict(args), {})
    payload = {"op": op, "args": args, "expect_rev": expect_rev, "actor": actor_to(actor)}
    try:
        if not wait and _failed_lately(_cache().read()):
            raise Refused("host_down", f"{hub()} did not answer a moment ago")
        answer = node.call(hub(), "groups.apply", payload | {"known": known}, WRITE_TIMEOUT_S)
    except Refused as error:
        if error.code != "host_down":
            raise
        _mark(failed_at=_now())
        if op == "set":
            return _queue(actor, args, known)
        text = (
            f"groups live on {hub()}, which does not answer: moves are kept and sent when it is "
            "back; other changes must wait"
        )
        raise Refused("host_down", text, host=hub(), status=error.extra.get("status")) from None
    try:
        return _keep(answer)
    except (KeyError, ValueError, TypeError):
        raise ActlError(f"the answer of {hub()} could not be read") from None


def _resolved(op: str, args: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """`args` with the agents this machine can find as `host/key`, and what it knows of them."""
    find, known = store.finder(), {}

    def one(text: Any) -> Any:
        try:
            rec = find(text) if isinstance(text, str) else None
        except NotFound:  # perhaps the hub knows it
            rec = None
        if rec is None:
            return text
        ref = ids.ref(rec.host, rec.key)
        known[ref] = {"cwd": rec.cwd, "git_common": rules.git_common(rec), "parent": rec.parent}
        return ref

    out = dict(args)
    for name in AGENT_ARGS.get(op, ()):
        value = out.get(name)
        if isinstance(value, list) and len(value) <= KNOWN_MAX:
            out[name] = list(dict.fromkeys(map(one, value)))
        elif isinstance(value, str):
            out[name] = one(value)
    return out, known


# -- moves kept for the hub


def _path(name: str) -> Path:
    return records.context().paths.state_dir / name


def _lines() -> list[bytes]:
    try:
        return [line for line in _path(QUEUE).read_bytes().split(b"\n") if line.strip()]
    except FileNotFoundError:
        return []


def pending() -> int:
    return len(_lines())


def _entry(line: bytes) -> dict[str, Any] | None:
    try:
        found = json.loads(line)
        whole = {"id", "at", "args", "actor"} <= set(found) and found["op"] == "set"
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    return found if whole else None


def _write(entries: list[dict[str, Any]]) -> None:
    """Replace the queue at once; call while locked."""
    path = _path(QUEUE)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f"{QUEUE}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(entry) + "\n" for entry in entries)
    os.replace(temporary, path)


def _read() -> list[dict[str, Any]]:
    """The queued moves; lines cut short are dropped from the file. Call while locked."""
    lines = _lines()
    entries = [entry for entry in map(_entry, lines) if entry]
    if len(entries) < len(lines):
        store.journal("group.dropped", {"reason": "torn", "lines": len(lines) - len(entries)})
        _write(entries)
    return entries


def _locked() -> Any:
    return JsonStore(_path(QUEUE)).lock()  # for every read and rewrite of the queue


def _queue(actor: Actor, args: dict[str, Any], known: dict[str, Any]) -> Registry:
    """Keep a move, and answer what the registry will be once the hub has it."""
    state, now = _cached(_cache().read()), iso(clock=records.context().clock)
    wanted = store.followed(state, "set", args)
    find = store.finder(known)
    predicted = ops.apply_op(
        state, "set", wanted, now=now, actor=actor, find=find, rule_types=rules.types()
    )
    entry = {"id": secrets.token_hex(16), "at": now, "op": "set", "args": args, "known": known}
    with _locked():
        entries = [*_read(), {**entry, "actor": actor_to(actor)}]
        if len(entries) > QUEUE_MAX:
            store.journal("group.dropped", {"reason": "full", "lines": len(entries) - QUEUE_MAX})
        _write(entries[-QUEUE_MAX:])
    return replace(predicted.registry, stale=True)


def replay() -> int:
    """Send the queued moves in order, until the hub stops answering; how many it took. One
    process at a time: the claim's lock ends with its process, so an orphaned claim never blocks."""
    if _is_hub():
        return 0
    _path(CLAIM).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(_path(CLAIM), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # another process is at it
        with _locked():
            entries = _read()
        done, sent = _send(entries)
        if done:
            with _locked():
                _write([entry for entry in _read() if entry["id"] not in done])
        return sent
    finally:
        os.close(fd)


def _send(entries: list[dict[str, Any]]) -> tuple[set[str], int]:
    """(ids to take off the queue, how many the hub applied)."""
    done: set[str] = set()
    sent = 0
    for entry in entries:
        payload = {"op": "set", "args": entry["args"], "expect_rev": None, "actor": entry["actor"]}
        payload |= {"at": entry["at"], "idem": entry["id"], "known": entry.get("known") or {}}
        try:
            node.call(hub(), "groups.apply", payload, timeout=WRITE_TIMEOUT_S)
            sent += 1
        except ActlError as error:
            if error.code == "host_down":
                _mark(failed_at=_now())
                break
            store.journal("group.dropped", {"id": entry["id"], "code": error.code})
        done.add(entry["id"])
    if done:  # the hub answers, and the copy here is out of date
        _mark(fetched_at=0, **({"failed_at": 0} if len(done) == len(entries) else {}))
    return done, sent


# -- node ops


def node_view(payload: dict) -> dict:
    state = store.load()
    return {"registry": to_dict(state.registry), "gone": dict(state.gone)}


def _text(value: Any) -> bool:
    return value is None or (isinstance(value, str) and len(value) <= PATH_MAX)


def _known(value: Any) -> dict[str, dict[str, Any]]:
    """What the sending machine says of the agents it names, checked: bounded, plain values."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > KNOWN_MAX:
        raise Refused("bad_request", f"known must be an object of at most {KNOWN_MAX} agents")
    out = {}
    for ref, given in value.items():
        host, key = ids.parse_ref(ref) if isinstance(ref, str) else (None, "")
        data = given if isinstance(given, dict) else {"cwd": 0}
        cwd, common, parent = data.get("cwd"), data.get("git_common"), data.get("parent")
        if not (host and ids.valid_host(host) and ids.valid_key(key) and _text(cwd)):
            raise Refused("bad_request", "known names agents as host/key with their cwd")
        if not (_text(common) and (parent is None or ids.valid_key(parent))):
            raise Refused("bad_request", "known holds a bad git_common or parent")
        out[ref] = {"cwd": cwd or "", "git_common": common or "", "parent": parent}
    return out


def node_apply(payload: dict) -> dict:
    own = records.context().host
    if hub() != own:
        raise Refused("unsupported", f"{own} is not the hub ({hub()} is)")
    op, args, expect = payload.get("op"), payload.get("args"), payload.get("expect_rev")
    if not (isinstance(op, str) and isinstance(args, dict) and type(expect) in (int, type(None))):
        raise Refused("bad_request", "groups.apply takes op, args and expect_rev")
    at, idem, known = payload.get("at"), payload.get("idem"), _known(payload.get("known"))
    if at is not None:
        when = parse(at) if isinstance(at, str) else 0.0
        if not when or when > _now() + AHEAD_MAX_S:
            raise Refused("bad_request", "at is not a time of the past")
        at = iso(when)  # one spelling, because times are compared as text
    if idem is not None and not (
        isinstance(idem, str) and len(idem) == 32 and set(idem) <= set("0123456789abcdef")
    ):
        raise Refused("bad_request", "idem must be 32 hex digits")
    actor = actor_from(payload)
    store.apply_local(op, actor, expect, args, at=at, idem=idem, known=known)
    return node_view(payload)
