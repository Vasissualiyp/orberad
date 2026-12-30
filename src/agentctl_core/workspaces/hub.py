"""Where workspaces live: the store on the machine `fleet.hub` names (as groups do). Elsewhere
they are read from there and cached, and a write is refused while that machine does not answer."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from agentctl_core.hosts import inventory, node
from agentctl_core.hosts.protocol import actor_from, actor_to
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Actor, Event, Workspace
from agentctl_core.workspaces.store import WorkspaceStore, prepare

FETCH_TIMEOUT_S = 4.0
WRITE_TIMEOUT_S = 8.0
CACHE_TTL_S = 30.0
RETRY_AFTER_FAIL_S = 30.0
CACHE = "workspaces-cache.json"
_NEVER_SENT = ("config", "off", "missing", "version")  # statuses of host_down

# panel type -> the check of its state; filled by the contributor
PANEL_CHECKS: dict[str, Callable[[dict], dict]] = {}
clock: Clock = SystemClock()
publisher: Callable[[Event], None] | None = None  # this server's bus, set by the contributor

_configs: dict[str, configuration.Config] = {}  # by config file
_stale = False
_seen: dict[str, tuple[int, str]] | None = None  # id -> what the watcher has published
_watching = threading.Lock()  # a write must not land between a watcher's fetch and its diff


def _paths() -> Paths:
    return Paths.from_env()


def hub() -> str:
    paths = _paths()
    key = str(paths.config_file)
    if key not in _configs:
        _configs[key] = configuration.load(paths)
    name = _configs[key].get("fleet.hub")
    return name if isinstance(name, str) and ids.valid_host(name) else inventory.own()


def _is_hub() -> bool:
    return hub() == inventory.own()


def _store() -> WorkspaceStore:
    paths = _paths()
    return WorkspaceStore(paths, journal=Journal(paths.journal_dir, clock=clock), clock=clock)


def _cache() -> JsonStore:
    return JsonStore(_paths().cache_dir / CACHE, clock=clock)


def _decode(items: Any) -> list[Workspace]:
    return [from_dict(Workspace, item) for item in items]


def _cached(data: Mapping[str, Any]) -> list[Workspace]:
    try:
        return _decode(data.get("items", []))
    except (ValueError, TypeError, KeyError):
        return []


def _keep(answer: Mapping[str, Any]) -> list[Workspace]:
    """Cache what the hub answered."""
    found = _decode(answer["workspaces"])
    _cache().write({"items": answer["workspaces"], "fetched_at": clock.now(), "failed_at": 0})
    return found


def view(*, max_age: float = CACHE_TTL_S) -> list[Workspace]:
    global _stale  # noqa: PLW0603
    if _is_hub():
        _stale = False
        return _store().list()
    data = _cache().read()
    failed = clock.now() - data.get("failed_at", 0) <= RETRY_AFTER_FAIL_S
    if not failed and "items" in data and clock.now() - data.get("fetched_at", 0) < max_age:
        _stale = False
        return _cached(data)
    if not failed:
        try:
            found = _keep(node.call(hub(), "workspaces.view", {}, timeout=FETCH_TIMEOUT_S))
            _stale = False
            return found
        except (ActlError, KeyError, ValueError, TypeError):
            _cache().update(lambda old: old | {"failed_at": clock.now()})
    _stale = True
    return _cached(data)


def stale() -> bool:
    """The last view came from the cache because the hub did not answer."""
    return _stale


def _owner(actor: Actor) -> None:
    if actor.role != "owner":
        raise Refused("viewer", "a viewer cannot change workspaces")


def _send(op: str, actor: Actor, **args: Any) -> dict:
    """Run a write on the hub; the cache is refreshed and this server told."""
    name = hub()
    payload = {"op": op, "actor": actor_to(actor), "device": actor.device, **args}
    with _watching:
        try:
            answer = node.call(name, "workspaces.write", payload, timeout=WRITE_TIMEOUT_S)
        except Refused as error:
            if error.code != "host_down":
                raise
            _cache().update(lambda old: old | {"failed_at": clock.now()})
            # Only a call that never left tells for sure; one that broke off may have landed.
            sure = error.extra.get("status") in _NEVER_SENT
            outcome = "nothing was saved" if sure else "the change may not have been saved"
            text = f"the machine that keeps workspaces ({name}) does not answer; {outcome}"
            raise Refused("host_down", text, host=name) from None
        try:
            found = _keep(answer)
            rev = int(answer["rev"])
        except (KeyError, ValueError, TypeError):
            raise ActlError(f"the answer of {name} could not be read") from None
        _remember(found)
    ident = args.get("id", "")
    _publish(ident, rev, op, actor.device)
    return answer


def save(
    id: str, name: str, root: Mapping[str, Any], expect_rev: int | None, actor: Actor
) -> Workspace:
    _owner(actor)
    if _is_hub():
        return _store().save(id, name, root, expect_rev, device=actor.device, checks=PANEL_CHECKS)
    name, root = prepare(id, name, root, PANEL_CHECKS)
    answer = _send("save", actor, id=id, name=name, root=root, expect_rev=expect_rev)
    try:
        return from_dict(Workspace, answer["workspace"])
    except (KeyError, ValueError, TypeError):
        raise ActlError(f"the answer of {hub()} could not be read") from None


def delete(id: str, expect_rev: int | None, actor: Actor) -> None:
    _owner(actor)
    if _is_hub():
        _store().delete(id, expect_rev, device=actor.device)
    else:
        _send("delete", actor, id=id, expect_rev=expect_rev)


def order(ids: Sequence[str], actor: Actor) -> list[Workspace]:
    _owner(actor)
    if _is_hub():
        return _store().order(ids, device=actor.device)
    return _decode(_send("order", actor, ids=list(ids))["workspaces"])


# -- changes made elsewhere


def _publish(id: str, rev: int, op: str, device: str | None = None) -> None:
    if publisher is None:
        return
    data: dict[str, Any] = {"id": id, "rev": rev, "op": op}
    if device:
        data["device"] = device
    publisher(Event("workspace.changed", data, ts=iso(clock=clock), origin="core"))


def _marks(found: Sequence[Workspace]) -> dict[str, tuple[int, str]]:
    return {w.id: (w.rev, w.updated_at) for w in found}


def _remember(found: Sequence[Workspace]) -> None:
    global _seen  # noqa: PLW0603
    _seen = _marks(found)


def watch(stop: threading.Event | None = None) -> None:
    """One pass of the worker: publish what was changed on the hub since the last one."""
    if _is_hub():
        return  # the hub's own journal tells its server
    with _watching:
        before = _seen
        if before is None:
            data = _cache().read()
            before = _marks(_cached(data)) if "items" in data else None
        found = view(max_age=0)
        if stale():
            return
        _remember(found)
    if before is None:
        return
    now = _marks(found)
    for ident, mark in now.items():
        if before.get(ident) != mark:
            _publish(ident, mark[0], "save")
    for ident, mark in before.items():
        if ident not in now:
            _publish(ident, mark[0], "delete")
    if [i for i in now if i in before] != [i for i in before if i in now]:
        _publish("", 0, "order")  # a new order alone changes no revision


# -- node ops


def _answer() -> list[dict]:
    return [to_dict(w) for w in _store().list()]


def node_view(payload: dict) -> dict:
    return {"workspaces": _answer()}


def node_write(payload: dict) -> dict:
    own = inventory.own()
    if hub() != own:
        raise Refused("unsupported", f"{own} is not the hub ({hub()} is)")
    op, ident, expect = payload.get("op"), payload.get("id", ""), payload.get("expect_rev")
    device, wanted = payload.get("device"), payload.get("ids", [])
    if not (
        op in ("save", "delete", "order")
        and isinstance(ident, str)
        and type(expect) in (int, type(None))
        and (device is None or (isinstance(device, str) and len(device) <= 64))
        and isinstance(wanted, list)
        and len(wanted) <= 1000
        and all(isinstance(i, str) for i in wanted)
    ):
        raise Refused("bad_request", "workspaces.write takes op and its arguments")
    _owner(actor_from(payload))
    store = _store()
    if op == "save":
        saved = store.save(
            ident,
            payload.get("name"),
            payload.get("root"),
            expect,
            device=device,
            checks=PANEL_CHECKS,
        )
        out: dict[str, Any] = {"workspace": to_dict(saved), "rev": saved.rev}
    elif op == "delete":
        out = {"rev": store.get(ident).rev}
        store.delete(ident, expect, device=device)
    else:
        store.order(wanted, device=device)
        out = {"rev": 0}
    return {**out, "workspaces": _answer()}
