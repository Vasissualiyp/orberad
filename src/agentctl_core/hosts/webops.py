"""The node operations for what the web page and the tools need of another machine, and how much
one request may carry. Everything in a payload is checked before the agent operations see it."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from typing import Any

from agentctl_core import agents
from agentctl_core.agents import rails
from agentctl_core.harness import registry
from agentctl_core.hosts import inventory, protocol
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.errors import bad_request as _bad
from agentctl_core.model import ids
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor, Agent, TurnPage

REMOTE_UPLOAD_MAX = 2_500_000  # bytes of a file sent to another machine (base64 fits a request)
REMOTE_OUTBOX_MAX = 5_000_000  # bytes of an outbox file fetched from one (base64 fits an answer)
REFS_MAX = 200  # refs in one search or delete_dead request
REF_MAX = 200  # characters of one ref
QUERY_MAX = 200
PATH_MAX = 4096
NAME_MAX = 255  # characters of a file name or a tool ref
KIND_MAX = 40
UPLOAD_TOO_BIG = "files for an agent on another machine can be at most 2.5 MB for now"


def local_call(name: str, *args: Any, **kwargs: Any) -> Any:
    """`agents.<name>(...)` on this machine; "planned" while this build lacks it."""
    function = getattr(agents, name, None)
    if function is not None:
        try:
            return function(*args, **kwargs)
        except NotImplementedError:
            pass
    raise Refused("planned", f"{name.replace('_', ' ')} comes later")


def get(payload: dict[str, Any], name: str, kind: type, default: Any = None) -> Any:
    """payload[name] of exactly that type; a missing or null one is the default."""
    value = payload.get(name)
    if value is None:
        return default
    if type(value) is not kind:
        raise _bad(f"{name} has the wrong type")
    return value


def _text(payload: dict[str, Any], name: str, most: int, *, least: int = 1) -> str:
    value = get(payload, name, str, "")
    if not least <= len(value) <= most:
        raise _bad(f"{name} must have {least} to {most} characters")
    return value


def own_ref(value: Any) -> str:
    """`value` as "host/key" of this machine, which holds nobody else's agents."""
    if not isinstance(value, str) or len(value) > REF_MAX:
        raise _bad("not an agent ref")
    host, key = ids.parse_ref(value)
    if host not in (None, inventory.own()):
        raise _bad("this node holds only its own agents")
    if not ids.valid_key(key):
        raise _bad("not an agent ref")
    return ids.ref(inventory.own(), key)


def ref_of(payload: dict[str, Any]) -> str:
    return own_ref(get(payload, "ref", str, ""))


def _refs(payload: dict[str, Any], *, least: int) -> list[str] | None:
    refs = get(payload, "refs", list)
    if refs is None:
        return None
    if not least <= len(refs) <= REFS_MAX:
        raise _bad(f"refs must name {least} to {REFS_MAX} agents")
    return [own_ref(ref) for ref in refs]


def _owner(payload: dict[str, Any]) -> Actor:
    actor = protocol.actor_from(payload)
    if actor.role != "owner":
        raise Refused("viewer", "a viewer can only look")
    return actor


def transcript(
    rec: Agent, since: str | None, limit: int, before: str | None, around: str | None
) -> TurnPage:
    harness = registry.get(rec.kind)
    if around is None:
        return harness.transcript(rec, since, limit, before=before)
    if "around" not in harness.caps:
        raise Refused("unsupported", "this agent's conversation cannot be opened at one turn")
    return harness.transcript(rec, None, limit, around=around)


def tool_output(rec: Agent, tool_ref: str) -> dict[str, Any]:
    harness = registry.get(rec.kind)
    if "tool_output" not in harness.caps:
        raise Refused("unsupported", "this agent's tool output cannot be read")
    return harness.tool_output(rec, tool_ref)


def _tool(payload: dict[str, Any]) -> dict[str, Any]:
    rec = agents.get(ref_of(payload))
    rails.check(protocol.actor_from(payload), "read", rec)
    return {"output": tool_output(rec, _text(payload, "tool_ref", NAME_MAX))}


def _complete_dir(payload: dict[str, Any]) -> dict[str, Any]:
    _owner(payload)
    return {"listing": to_dict(agents.complete_dir(_text(payload, "path", PATH_MAX, least=0)))}


def _models(payload: dict[str, Any]) -> dict[str, Any]:
    return {"models": to_dict(agents.model_catalogue(_text(payload, "kind", KIND_MAX)))}


def _choices(payload: dict[str, Any]) -> dict[str, Any]:
    _owner(payload)
    kind = None if payload.get("kind") is None else _text(payload, "kind", KIND_MAX)
    return {"options": to_dict(agents.start_options(kind=kind))}


def _search(payload: dict[str, Any]) -> dict[str, Any]:
    query = _text(payload, "query", QUERY_MAX, least=0)
    limit = get(payload, "limit", int, 50)
    found = agents.search(query, refs=_refs(payload, least=0), limit=limit)
    return {"result": to_dict(found)}


def _delete_dead(payload: dict[str, Any]) -> dict[str, Any]:
    refs = _refs(payload, least=1)
    if refs is None:
        raise _bad("refs is missing")
    actor, dry_run = protocol.actor_from(payload), get(payload, "dry_run", bool, True)
    return {"results": to_dict(agents.delete_dead(refs, actor=actor, dry_run=dry_run))}


def _upload(payload: dict[str, Any]) -> dict[str, Any]:
    actor, ref = _owner(payload), ref_of(payload)
    name, batch = _text(payload, "name", NAME_MAX), get(payload, "batch", str)
    encoded = get(payload, "data", str, "")
    if len(encoded) > REMOTE_UPLOAD_MAX * 4 // 3 + 4:  # before anything is decoded
        raise _bad(UPLOAD_TOO_BIG)
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise _bad("data is not base64") from None
    if len(data) > REMOTE_UPLOAD_MAX:
        raise _bad(UPLOAD_TOO_BIG)
    done = agents.upload(ref, name, iter([data]), length=len(data), batch=batch, actor=actor)
    return {"upload": to_dict(done)}


def _outbox(payload: dict[str, Any]) -> dict[str, Any]:
    """The list of the agent's outbox, or with `name` one file of it."""
    ref = ref_of(payload)
    if payload.get("name") is None:
        return {"files": to_dict(agents.outbox_list(ref))}
    name = _text(payload, "name", NAME_MAX)
    chunks, size = agents.outbox_open(ref, name)
    if size > REMOTE_OUTBOX_MAX:
        next(chunks, b"")  # once begun, closing it closes the file
        getattr(chunks, "close", lambda: None)()
        limit = REMOTE_OUTBOX_MAX // 1_000_000
        raise _bad(f"files from an agent on another machine can be at most {limit} MB for now")
    return {"name": name, "size": size, "data": base64.b64encode(b"".join(chunks)).decode()}


OPS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "tool": _tool,
    "complete-dir": _complete_dir,
    "models": _models,
    "choices": _choices,
    "search": _search,
    "delete_dead": _delete_dead,
    "upload": _upload,
    "outbox": _outbox,
}
