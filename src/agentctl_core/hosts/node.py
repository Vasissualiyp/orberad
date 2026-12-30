"""Call a node operation on a host, and serve one on this machine (`actl node call OP`)."""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, BinaryIO

from agentctl_core import __version__
from agentctl_core.agents import rails, records
from agentctl_core.hosts import inventory, protocol, transport
from agentctl_core.hosts import ops as builtin_ops
from agentctl_core.kernel import redact, text
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.contrib import NodeOp
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.model.types import Event

TIMEOUT_S = 20.0  # an ordinary call; the host's `timeout` caps it, a longer call only lengthens

_registered: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def _down(host: str, status: str, message: str) -> Refused:
    return Refused("host_down", message, host=host, status=status)


def call(host: str, op: str, payload: Mapping[str, Any], timeout: float = TIMEOUT_S) -> dict:
    """Run `op` on `host`. Errors of the op come back as their classes; a host that cannot be
    asked raises Refused("host_down") with the host's status (contract 9.2)."""
    if host == inventory.own():
        # the round trip makes this machine behave like any other
        sent = {**json.loads(json.dumps(payload)), "from": host}
        return json.loads(json.dumps(dispatch(op, sent)))
    conf = inventory.get(host)
    if conf.error:
        raise _down(host, "config", f"{host}: {conf.error}")
    if conf.mode == "off":
        raise _down(host, "off", f"{host} is switched off in the config")
    if conf.mode == "agentless":
        raise Refused("unsupported", f"{host} has no actl node: read and send only", host=host)
    limit = min(timeout, conf.timeout) if timeout <= TIMEOUT_S else max(timeout, conf.timeout)
    sent = protocol.request(op, payload, sender=inventory.own())
    try:
        argv = [*conf.node, "node", "call", op]
        code, out, err = transport.get(conf).run(conf, argv, input=sent, timeout=limit)
    except ActlError:
        raise
    except Exception as error:  # a transport of a plugin
        raise _down(
            host, "unreachable", f"{host} cannot be reached: {type(error).__name__}"
        ) from error
    if not any(line.startswith(protocol.MARK.encode()) for line in out.split(b"\n")):
        raise _down(host, *_failure(host, code, out, err, limit))
    try:
        return protocol.parse_answer(out, host=host)
    except protocol.Garbled as error:
        raise _down(host, "garbled", str(error)) from None
    except protocol.WrongVersion as error:
        message = str(error) if str(error).startswith(f"{host} ") else f"{host}: {error}"
        raise _down(host, "version", message) from None


def _failure(host: str, code: int, out: bytes, err: bytes, limit: float) -> tuple[str, str]:
    """(status, text) of a call that brought no answer."""
    reason = err.decode(errors="replace").strip()
    first = text.one_line(redact.text(reason.split("\n")[0]), 200) or "no reason given"
    if code == 255 and reason == f"timed out after {limit:g} s":
        return "timeout", f"{host} did not answer within {limit:g} s"
    if code == 255:
        return "unreachable", f"{host} cannot be reached: {first}"
    if code == 127 or "not found" in reason or "No such file" in reason:
        return "missing", f"actl is not installed on {host}: run actl hosts setup {host}"
    start = text.one_line(redact.text(out[:200].decode(errors="replace")), 200)
    return "garbled", f"{host} gave no answer: {start or first}"


def register(items: Iterable[NodeOp]) -> None:
    """The `core.node_ops` items. A built-in op cannot be replaced."""
    _registered.clear()
    for item in items:
        if item.op not in builtin_ops.BUILTIN:
            _registered[item.op] = item.handler
            continue
        ctx = records.context()
        data = {"error": f"node op {item.op} is built in; the other one is skipped"}
        ctx.journal.append(Event("hosts.node_op", data, ts=iso(clock=ctx.clock)))


def ops() -> tuple[str, ...]:
    return tuple(sorted({*builtin_ops.BUILTIN, *_registered}))


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
    handler = builtin_ops.BUILTIN.get(op) or _registered.get(op)
    if handler is None:
        raise Refused("unsupported", f"no node op {op!r}")
    result = handler(payload)
    if not isinstance(result, dict):
        raise Refused("bad_request", "a node op must answer an object")
    return result


def _write(stdout: BinaryIO, answer: bytes) -> int:
    stdout.write(answer)
    stdout.flush()
    return 0


def fail(error: BaseException, stdout: BinaryIO) -> int:
    """Write one error answer."""
    try:
        host = inventory.own()
    except ActlError:  # a broken config is what is being reported
        host = "?"
    return _write(stdout, protocol.answer_error(error, host=host, version=__version__))


def _explain(result: dict[str, Any], code: str, why: str) -> None:
    """The reason, also for each agent that an op over several of them left alone."""
    for name in ("results", "items"):
        for row in result[name] if isinstance(result.get(name), list) else []:
            if isinstance(row, dict) and row.get("code") == code:
                row["why"] = why


def serve(
    argv: Sequence[str],
    stdin: BinaryIO,
    stdout: BinaryIO,
    *,
    inside: Callable[[], str | None] = rails.inside_agent,
    relay: Callable[[], str] = rails.relay_state,
) -> int:
    """Answer the one request on stdin. The exit code is 0 for error answers too. A person or an
    agent the request speaks of is one only where `relay` (rails.relay_state) lets it be believed;
    else the person is none and the agent an unknown one."""
    lost: tuple[str, str, str] | None = None  # (relay state, code, why) of who is not believed
    try:
        if len(argv) != 1:
            raise Refused("bad_request", "usage: actl node call OP")
        payload = protocol.read_request(stdin.read(protocol.REQUEST_MAX + 1), argv[0])
        # An agent that runs this command stays an agent, whatever its request says.
        agent = inside()
        if agent and isinstance(payload.get("actor"), dict):
            payload["actor"] = {**payload["actor"], "human": False, "agent": agent}
            if argv[0] == "start":
                builtin_ops.check_own_labels(payload, agent)
        actor = payload.get("actor")
        nobody = {**actor, "human": False} if isinstance(actor, dict) and not agent else {}
        named = protocol.actor_from({"actor": nobody}).agent not in (None, rails.UNKNOWN)
        if nobody and (named or actor.get("human")) and not rails.believed(state := relay()):
            payload["actor"] = nobody | ({"agent": rails.UNKNOWN} if named else {})
            if named or actor.get("agent") is None:
                why = rails.relay_refusal(inventory.own(), state, agent=named)
                lost = (state, "inside_agent" if named else "human_only", why)

        def not_over_ssh() -> str:  # the same rule for a tap of a person channel
            state = relay()
            return "" if rails.believed(state) else rails.relay_refusal(inventory.own(), state)

        before = builtin_ops.SSH_CHECK.set(not_over_ssh)
        try:
            with contextlib.redirect_stdout(sys.stderr):  # stray prints must not reach the answer
                result = dispatch(argv[0], payload)
        finally:
            builtin_ops.SSH_CHECK.reset(before)
        if lost:
            _explain(result, *lost[1:])
        answer = protocol.answer_ok(result, host=inventory.own(), version=__version__)
    except Exception as error:
        if not isinstance(error, ActlError):
            print(f"actl node: {type(error).__name__}: {error}", file=sys.stderr)
        if lost and isinstance(error, Refused) and error.code == lost[1]:
            # not over a tap's own reason, nor over what no agent may do, whichever it is
            person = lost[1] == "human_only" and "channel" not in error.extra
            if person or "by_ref" in error.extra:
                error = Refused(lost[1], lost[2], relay=lost[0])
        return fail(error, stdout)
    return _write(stdout, answer)
