"""The built-in node operations: what one machine does for another."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import platform
import shutil
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import replace
from typing import Any

from agentctl_core import INTERFACE_VERSION, __version__, agents
from agentctl_core.agents import rails, taps, uploads
from agentctl_core.agents.lifecycle import continue_one
from agentctl_core.hosts import inventory, protocol, webops
from agentctl_core.hosts.webops import get as _get
from agentctl_core.hosts.webops import local_call
from agentctl_core.hosts.webops import ref_of as _ref
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel import plugincode
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model import types
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Answer, StartSpec

DUMP_MAX = 2000
TRANSCRIPT_MAX = 200
ATTACHMENTS_MAX = 20
# action -> the type its arguments decode into, beside `expect_since`; None: no spec
ACTS: dict[str, str | None] = {
    **dict.fromkeys(("send", "kill", "answer", "set_user_fields", "delete", "revive", "set_model")),
    "continue": None,
    "handoff_preview": "HandoffSpec",
    "handoff": "HandoffSpec",
    "duplicate": "DuplicateSpec",
}
LATER = ("grep",)
# why a tap's way in is not good enough, "" when it is. Only `node.serve` sets one: called inside
# a process, never good enough.
SSH_CHECK: ContextVar[Callable[[], str]] = ContextVar(
    "over_ssh", default=lambda: "the request did not come over ssh"
)


def _planned(what: str) -> Refused:
    return Refused("planned", f"{what} comes later")


def _build(cls: type, data: Any) -> Any:
    try:
        return from_dict(cls, data)
    except (TypeError, ValueError) as error:
        raise Refused("bad_request", str(error)) from None


def _info(payload: dict[str, Any]) -> dict[str, Any]:
    from agentctl_core.hosts import node  # node imports this module

    return {
        "host": inventory.own(),
        "version": __version__,
        "interface": INTERFACE_VERSION,
        "protocol": protocol.PROTOCOL,
        "python": platform.python_version(),
        "ops": list(node.ops()),
        "tmux": shutil.which(os.environ.get("ACTL_TMUX_BIN") or "tmux") is not None,
        "tmux_socket": _tmux_socket(),
    }


def _tmux_socket() -> str:
    """Where the program's own tmux server of this machine listens (made or not)."""
    paths = Paths.from_env()
    return str(configuration.load(paths).get("tmux.socket", "") or paths.tmux_socket())


def _dump(payload: dict[str, Any]) -> dict[str, Any]:
    """Every record, newest first; only the revision when the caller has that one already."""
    found = agents.list_agents(include_dead=_get(payload, "dead", bool, True))
    dumped = [to_dict(r) for r in sorted(found, key=lambda r: r.state_since, reverse=True)]
    dumped = dumped[:DUMP_MAX]
    encoded = json.dumps(dumped, sort_keys=True).encode()
    rev = hashlib.sha1(encoded, usedforsecurity=False).hexdigest()[:12]
    answer = {"host": inventory.own(), "rev": rev, "version": __version__}
    answer["interface"] = INTERFACE_VERSION
    if payload.get("have") == rev:
        return {**answer, "same": True}
    return {**answer, "records": dumped}


def check_own_labels(payload: dict[str, Any], agent: str) -> None:
    """For a start that `agent`, on this machine, asks of the node itself: nothing relayed it."""
    spec = _build(StartSpec, {**_get(payload, "spec", dict, {}), "actor": {"surface": "cli"}})
    rails.check_labels(replace(spec, actor=types.Actor("cli", agent=agent)))


def _start(payload: dict[str, Any]) -> dict[str, Any]:
    spec = _build(StartSpec, {**_get(payload, "spec", dict, {}), "actor": {"surface": "core"}})
    spec = replace(
        spec, actor=protocol.actor_from(payload), host=None, join_project=None, group=None
    )
    return {"agent": to_dict(agents.start(spec))}


def _attached(ref: str, args: dict[str, Any], text: str) -> str:
    """`text` with the lines that name the agent's uploaded files."""
    items = _get(args, "attachments", list)
    if items is None:
        return text
    if len(items) > ATTACHMENTS_MAX or any(type(item) is not dict for item in items):
        raise Refused("bad_request", f"attachments are at most {ATTACHMENTS_MAX} objects")
    return uploads.compose(text, items, ref=ref)


def _act(payload: dict[str, Any]) -> dict[str, Any]:
    action = payload.get("action")
    if action not in ACTS:
        raise Refused("bad_request", f"unknown action {str(action)[:40]!r}")
    ref, actor = _ref(payload), protocol.actor_from(payload)
    args = _get(payload, "args", dict, {})
    since = _get(args, "expect_since", str)
    if action == "send":
        text, enter = _get(args, "text", str, ""), _get(args, "enter", bool, True)
        sent = {"force": _get(args, "force", bool, False), "typed": _get(args, "typed", str)}
        text = _attached(ref, args, text)
        rec = agents.send(ref, text, actor=actor, expect_since=since, enter=enter, **sent)
    elif action == "kill":
        rec = agents.kill(ref, actor=actor, expect_since=since)
    elif action == "revive":
        rec = local_call("revive", ref, actor=actor, expect_since=since)
    elif action == "continue":
        rec = continue_one(ref, actor=actor)
    elif action == "set_user_fields":
        rec = agents.set_user_fields(ref, _get(args, "fields", dict, {}), actor=actor)
    elif action == "answer":
        rec = _answer(ref, actor, since or "", args)
    elif action == "delete":
        expect = {} if since is None else {"expect_since": since}
        local_call("delete", ref, actor=actor, **expect)
        return {"agent": None}
    elif action == "set_model":
        rec = local_call("set_model", ref, _get(args, "model", str, ""), actor=actor)
    else:
        cls = getattr(types, ACTS[action] or "", None)
        if cls is None:
            raise _planned(action)
        rec = local_call(action, ref, _build(cls, args), actor=actor)
        if action == "handoff_preview":
            return {"preview": to_dict(rec)}
    return {"agent": to_dict(rec)}


def _answer(ref: str, actor: types.Actor, since: str, args: dict[str, Any]) -> types.Agent:
    """An answer; with `channel` it is a tap that the sending machine took from a linked chat."""
    answer = _build(Answer, args.get("answer"))
    shown, channel = _get(args, "shown", str), _get(args, "channel", str)
    bound = {} if shown is None else {"shown": shown}
    if channel is None:
        return local_call("answer", ref, answer, actor=actor, expect_since=since, **bound)
    _check_channel(channel, actor)
    tap = taps.mint(channel, ref, shown or "", answer, lambda: True)
    try:
        return local_call("answer", ref, answer, actor=actor, expect_since=since, tap=tap, **bound)
    finally:
        taps.done(tap)


def _check_channel(channel: str, actor: types.Actor) -> None:
    """Whether a tap of this channel from another machine counts here. The refusals carry
    `channel`, which tells the sender this node knows about channels."""
    allowed = configuration.load(Paths.from_env()).get("agents.answer_from", [])
    why = ""
    if actor.agent is not None:
        why = "an agent cannot do this; ask the person"
    elif actor.surface != f"plugin:{channel.partition('.')[0]}":
        why = "the channel is another plugin's"
    elif channel not in allowed:
        why = "[agents] answer_from of this machine does not list the channel"
    elif plugincode.acting("core"):
        why = "a plugin's code asks"
    else:
        why = SSH_CHECK.get()()
    if why:
        raise Refused("human_only", why, channel="refused")


def _peek(payload: dict[str, Any]) -> dict[str, Any]:
    lines, ansi = _get(payload, "lines", int, 200), _get(payload, "ansi", bool, False)
    fit, extra = _get(payload, "fit", list), {}
    if fit is not None:
        sizes = len(fit) == 2 and all(type(n) is int for n in fit)
        if not (sizes and 20 <= fit[0] <= 500 and 5 <= fit[1] <= 300):
            raise Refused("bad_request", "fit is [columns 20-500, rows 5-300]")
        extra["fit"] = (fit[0], fit[1])
    actor = protocol.actor_from(payload)
    pane = agents.peek(_ref(payload), actor=actor, lines=lines, ansi=ansi, **extra)
    return {"pane": to_dict(pane)}


def _transcript(payload: dict[str, Any]) -> dict[str, Any]:
    rec = agents.get(_ref(payload))
    rails.check(protocol.actor_from(payload), "read", rec)
    limit = max(1, min(_get(payload, "limit", int, 40), TRANSCRIPT_MAX))
    since, before = _get(payload, "since", str), _get(payload, "before", str)
    page = webops.transcript(rec, since, limit, before, _get(payload, "around", str))
    return {"page": to_dict(page)}


def _sessions(payload: dict[str, Any]) -> dict[str, Any]:
    wanted = {name: _get(payload, name, str) for name in ("kind", "cwd", "query")}
    found = local_call("sessions", host=None, limit=_get(payload, "limit", int, 50), **wanted)
    return {"sessions": to_dict(found)}


def _later(op: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def handler(payload: dict[str, Any]) -> dict[str, Any]:
        raise _planned(f"node op {op}")

    return handler


BUILTIN: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "info": _info,
    "dump": _dump,
    "start": _start,
    "act": _act,
    "peek": _peek,
    "transcript": _transcript,
    "sessions": _sessions,
    "sweep": lambda p: importlib.import_module("agentctl_core.hosts.sweep").local_sweep(p),
    **webops.OPS,
    **{op: _later(op) for op in LATER},
}
