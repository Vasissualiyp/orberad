"""Every agent operation on an agent of any machine: find it in the fleet, then do the operation
here or through the node of the machine that holds it. Finding and asking live in `reach`, the
operations over several machines at once in `fanout`; all are used through this module."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.agents import rails, stamp, taps, uploads
from agentctl_core.agents.lifecycle import continue_one as continue_here
from agentctl_core.agents.send import clean_text
from agentctl_core.hosts import agentless, fleet, inventory, webops
from agentctl_core.hosts.fanout import delete_dead, search  # noqa: F401 - part of this module
from agentctl_core.hosts.reach import (
    agentless_conf,
    elsewhere,
    fields,
    garbled,
    not_agentless,
    ref_of,
    remote,
    resolve,
)
from agentctl_core.hosts.webops import local_call
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import (
    Actor,
    Agent,
    Answer,
    DirListing,
    ModelInfo,
    OutboxFile,
    PaneText,
    SessionList,
    StartOptions,
    StartSpec,
    TurnPage,
    Upload,
)

# the actor of the reads that name none: a node lets only the owner browse directories
OWNER = Actor("web")
# what a node answers to an act, when it is not ("agent", "Agent")
ANSWERS = {"delete": None, "handoff_preview": ("preview", "HandoffPreview")}


def get(ref: str, *, max_age: float | None = None, wait: float | None = None) -> Agent:
    return resolve(ref, max_age=max_age, wait=wait)


TOOLS_SINCE = (1, 5)  # the interface whose StartSpec has `tools` (and whose nodes report it)


def start(spec: StartSpec) -> Agent:
    """Here, or on `spec.host`; the actor goes along, so that its machine counts its starts."""
    spec = rails.start_tools(spec)  # the other machine does not have the caller's record
    host = spec.host
    if host is None or host == inventory.own():
        return local_call("start", spec)
    if inventory.get(host).mode == "agentless":
        raise Refused("unsupported", f"{host} is agentless: agents cannot be started there")
    if spec.tools == "read":
        _check_reads(host)
    body = to_dict(replace(spec, host=None))
    del body["actor"]  # travels beside the spec, without the device it came from
    rails.check_labels(spec)  # the other machine cannot see which plugin asks
    return remote(host, "start", {"spec": body}, spec.actor, ("agent", "Agent"))


def send(
    ref: str,
    text: str,
    *,
    actor: Actor,
    expect_since: str | None = None,
    enter: bool = True,
    force: bool = False,
    attachments: Sequence[Mapping[str, Any]] | None = None,
    typed: str | None = None,
) -> Agent:
    """`agents.send` wherever the agent is; an older node ignores `typed`."""
    rec = resolve(ref)
    conf = agentless_conf(rec)
    if conf is None:
        args = {"expect_since": expect_since, "enter": enter, "force": force}
        if typed is not None and typed != text:
            args["typed"] = typed
        wire = {"text": text, **args}
        if attachments and rec.host == inventory.own():
            text = uploads.compose(text, attachments, ref=ref_of(rec))
        elif attachments:
            wire["attachments"] = [dict(item) for item in attachments]
        if rec.host != inventory.own() and (hop := stamp.sender(actor).get("hop")):
            actor = replace(actor, hop=hop)  # the other machine has no record of the sender
        return _act(rec, "send", actor, wire, text, **args)
    if attachments:
        raise Refused("unsupported", f"{rec.host} is agentless: files cannot be sent there")
    # What runs in the pane is often a shell: an agent's text would run as commands there.
    rails.check(replace(actor, human=actor.human and not actor.agent), "send_force", None)
    try:
        agentless.send(conf, rec.x["pane"], clean_text(text), enter=enter)
    finally:
        fleet.touch(rec.host)
    return rec


def peek(
    ref: str,
    *,
    actor: Actor,
    lines: int = 200,
    ansi: bool = False,
    fit: tuple[int, int] | None = None,
) -> PaneText:
    rec = resolve(ref)
    conf = agentless_conf(rec)
    if conf is not None:
        rails.check(actor, "read", None)
        return agentless.capture(conf, rec.x["pane"], lines=lines, ansi=ansi)
    if rec.host == inventory.own():
        extra = {} if fit is None else {"fit": fit}
        return local_call("peek", ref_of(rec), actor=actor, lines=lines, ansi=ansi, **extra)
    payload = {"ref": ref_of(rec), "lines": lines, "ansi": ansi}
    if fit is not None:
        payload["fit"] = list(fit)
    return remote(rec.host, "peek", payload, actor, ("pane", "PaneText"), write=False)


def transcript(
    ref: str,
    *,
    actor: Actor,
    since: str | None = None,
    before: str | None = None,
    limit: int = 40,
    around: str | None = None,
) -> TurnPage:
    rec = not_agentless(resolve(ref))
    if rec.host == inventory.own():
        rails.check(actor, "read", rec)
        return webops.transcript(rec, since, limit, before, around)
    payload = {"ref": ref_of(rec), "since": since, "before": before, "limit": limit}
    if around is not None:
        payload["around"] = around
    return remote(rec.host, "transcript", payload, actor, ("page", "TurnPage"), write=False)


def kill(ref: str, *, actor: Actor, expect_since: str | None = None) -> Agent:
    return _act(
        resolve(ref), "kill", actor, {"expect_since": expect_since}, expect_since=expect_since
    )


def answer(
    ref: str,
    answer: Answer,
    *,
    actor: Actor,
    expect_since: str,
    shown: str | None = None,
    tap: Any = None,
) -> Agent:
    """`agents.answer` wherever the agent is. A `tap` (agents.taps) is checked here; the other
    machine checks again that the channel may answer there, and what was shown."""
    rec = resolve(ref)
    wire = {"answer": to_dict(answer), "expect_since": expect_since}
    keywords: dict[str, Any] = {"expect_since": expect_since}
    if shown is not None:
        wire["shown"] = keywords["shown"] = shown
    if tap is not None:
        keywords["tap"] = tap
    if tap is None or rec.host == inventory.own():
        return _act(rec, "answer", actor, wire, answer, **keywords)
    not_agentless(rec)
    taps.take(tap)
    try:
        known = tap.answer == answer and tap.digest == shown
        if not (known and rails.tap_holds(tap, ref_of(rec)) and actor.agent is None):
            raise Refused("human_only", "only a person can do this")
        return _act(rec, "answer", actor, wire | {"channel": tap.channel})
    except Refused as error:
        # an older node ignores the channel and finds no person in the actor
        if error.code != "human_only" or "channel" in error.extra:
            raise
        raise Refused("unsupported", f"update actl on {rec.host}", host=rec.host) from None


def set_user_fields(ref: str, fields: Mapping[str, Any], *, actor: Actor) -> Agent:
    return _act(resolve(ref), "set_user_fields", actor, {"fields": dict(fields)}, fields)


def delete(ref: str, *, actor: Actor, expect_since: str | None = None) -> str:
    """Remove the record of a dead agent; returns its "host/key"."""
    rec = resolve(ref)
    expect = {} if expect_since is None else {"expect_since": expect_since}
    _act(rec, "delete", actor, expect, **expect)
    if rec.host != inventory.own():
        fleet.drop(rec.host, [rec.key])
    return ref_of(rec)


def continue_one(ref: str, *, actor: Actor) -> Agent:
    """Send "continue" to one agent whose limit has ended."""
    rec = not_agentless(resolve(ref))
    if rec.host == inventory.own():
        return continue_here(ref_of(rec), actor=actor)
    payload = {"action": "continue", "ref": ref_of(rec), "args": {}}
    return remote(rec.host, "act", payload, actor, ("agent", "Agent"))


def handoff_preview(ref: str, spec: Any, *, actor: Actor) -> Any:
    return _act(resolve(ref), "handoff_preview", actor, to_dict(spec), spec)


def handoff(ref: str, spec: Any, *, actor: Actor) -> Agent:
    return _act(_copied(resolve(ref), actor), "handoff", actor, to_dict(spec), spec)


def duplicate(ref: str, spec: Any, *, actor: Actor) -> Agent:
    return _act(_copied(resolve(ref), actor), "duplicate", actor, to_dict(spec), spec)


def _copied(rec: Agent, actor: Actor) -> Agent:
    if rec.host != inventory.own():
        rails.check_remote_tools(actor, rec)
    return rec


def _check_reads(host: str) -> None:
    """A machine whose core predates StartSpec.tools would drop it and start a full agent: refuse
    unless it reported an interface of at least TOOLS_SINCE (unknown is refused too)."""
    found = fleet.interface_of(host) or ""
    try:
        known = tuple(int(part) for part in found.split(".")[:2]) >= TOOLS_SINCE
    except ValueError:
        known = False
    if not known:
        text = f"{host} has not said it can start agents with reading tools only: update actl there"
        raise Refused("unsupported", text, host=host)


def revive(ref: str, *, actor: Actor, expect_since: str | None = None) -> Agent:
    return _act(
        resolve(ref), "revive", actor, {"expect_since": expect_since}, expect_since=expect_since
    )


def set_model(ref: str, model: str, *, actor: Actor) -> Agent:
    return _act(resolve(ref), "set_model", actor, {"model": model}, model)


def tool_output(ref: str, tool_ref: str, *, actor: Actor) -> dict[str, Any]:
    """{"text", "bytes", "truncated"} of one tool call of an agent."""
    rec = not_agentless(resolve(ref))
    if rec.host == inventory.own():
        rails.check(actor, "read", rec)
        return webops.tool_output(rec, tool_ref)
    payload = {"ref": ref_of(rec), "tool_ref": tool_ref}
    result = remote(rec.host, "tool", payload, actor, None, write=False)
    return fields(rec.host, result.get("output"), text=str, bytes=int, truncated=bool)


def sessions(
    *,
    host: str | None = None,
    kind: str | None = None,
    cwd: str | None = None,
    query: str | None = None,
    limit: int = 50,
) -> SessionList:
    """The past and present sessions of one machine, this one by default."""
    wanted = {"kind": kind, "cwd": cwd, "query": query, "limit": limit}
    if (far := elsewhere(host)) is None:
        return local_call("sessions", host=None, **wanted)
    answers = ("sessions", "SessionList")
    found = remote(far, "sessions", wanted, None, answers, write=False)
    for session in found.sessions:
        if session.host != far or not (session.ref or f"{far}/").startswith(f"{far}/"):
            raise garbled(far)
    return found


def complete_dir(host: str | None, path: str) -> DirListing:
    if (far := elsewhere(host)) is None:
        return local_call("complete_dir", path)
    answers = ("listing", "DirListing")
    return remote(far, "complete-dir", {"path": path}, OWNER, answers, write=False)


def models(kind: str, *, host: str | None = None) -> tuple[ModelInfo, ...]:
    if (far := elsewhere(host)) is None:
        return local_call("model_catalogue", kind)
    return remote(far, "models", {"kind": kind}, None, ("models", "ModelInfo*"), write=False)


def start_options(host: str | None, *, kind: str | None = None) -> StartOptions:
    if (far := elsewhere(host)) is None:
        return local_call("start_options", kind=kind)
    answers = ("options", "StartOptions")
    return remote(far, "choices", {"kind": kind}, OWNER, answers, write=False)


def upload(ref: str, name: str, data: bytes, *, batch: str | None, actor: Actor) -> Upload:
    rec = not_agentless(resolve(ref))
    if rec.host == inventory.own():
        more = {"length": len(data), "batch": batch, "actor": actor}
        return local_call("upload", ref_of(rec), name, iter([data]), **more)
    if len(data) > webops.REMOTE_UPLOAD_MAX:
        raise Refused("bad_request", webops.UPLOAD_TOO_BIG)
    encoded = base64.b64encode(data).decode()
    payload = {"ref": ref_of(rec), "name": name, "batch": batch, "data": encoded}
    return remote(rec.host, "upload", payload, actor, ("upload", "Upload"))


def outbox_list(ref: str) -> tuple[OutboxFile, ...]:
    rec = not_agentless(resolve(ref))
    if rec.host == inventory.own():
        return local_call("outbox_list", ref_of(rec))
    answers = ("files", "OutboxFile*")
    return remote(rec.host, "outbox", {"ref": ref_of(rec)}, None, answers, write=False)


def outbox_open(ref: str, name: str) -> bytes:
    """One published file, whole."""
    rec = not_agentless(resolve(ref))
    if rec.host == inventory.own():
        return b"".join(local_call("outbox_open", ref_of(rec), name)[0])
    payload = {"ref": ref_of(rec), "name": name}
    result = remote(rec.host, "outbox", payload, None, None, write=False)
    encoded = fields(rec.host, result, data=str)["data"]
    if len(encoded) <= webops.REMOTE_OUTBOX_MAX * 4 // 3 + 4:
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise garbled(rec.host) from None
        if len(data) <= webops.REMOTE_OUTBOX_MAX:
            return data
    raise garbled(rec.host)


def _act(
    rec: Agent, action: str, actor: Actor, wire: Mapping[str, Any], *more: Any, **keywords: Any
) -> Any:
    """Here `agents.<action>(ref, *more, actor=actor, **keywords)`; elsewhere the node op "act"
    with `wire` as its arguments."""
    not_agentless(rec)
    if rec.host == inventory.own():
        return local_call(action, ref_of(rec), *more, actor=actor, **keywords)
    payload = {"action": action, "ref": ref_of(rec), "args": dict(wire)}
    answers = ANSWERS.get(action, ("agent", "Agent"))
    return remote(rec.host, "act", payload, actor, answers, write=action != "handoff_preview")
