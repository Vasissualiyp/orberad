"""The node protocol: a JSON request on stdin, and the last marked line of stdout as the answer."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from orberad.kernel import redact, text
from orberad.kernel.errors import (
    REFUSED_CODES,
    Ambiguous,
    Conflict,
    HarnessError,
    NotFound,
    OrberadError,
    RateLimited,
    Refused,
    TmuxError,
)
from orberad.model import ids
from orberad.model.types import SURFACES, Actor

PROTOCOL = 1
MARK = "ORBERAD-NODE "
REQUEST_MAX = 4 * 1024 * 1024
TEXT_MAX = 500
_EXTRA_KEY = re.compile(r"[a-z_]{1,30}")
_PLUGIN_SURFACE = re.compile(r"plugin:[a-z][a-z0-9-]{0,39}")


class Garbled(OrberadError):
    code = "garbled"


class WrongVersion(OrberadError):
    code = "version"


def request(op: str, payload: Mapping[str, Any], *, sender: str) -> bytes:
    return json.dumps({"v": PROTOCOL, "op": op, "from": sender, "payload": dict(payload)}).encode()


def _json(data: bytes | str) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return None


def read_request(data: bytes, op: str) -> dict[str, Any]:
    """The payload, with "from" added."""
    body = _json(data) if len(data) <= REQUEST_MAX else None
    if not isinstance(body, dict):
        raise Refused("bad_request", "the request is not a JSON object of at most 4 MiB")
    if body.get("v") != PROTOCOL:
        raise WrongVersion(f"this node speaks protocol {PROTOCOL}")
    payload, sender = body.get("payload"), body.get("from")
    if body.get("op") != op or not isinstance(payload, dict):
        raise Refused("bad_request", "the request names another op or has no payload object")
    if not isinstance(sender, str) or not ids.valid_host(sender):
        raise Refused("bad_request", "the request does not say which host sends it")
    return {**payload, "from": sender}


def _answer(body: Mapping[str, Any], host: str, version: str) -> bytes:
    whole = {"ok": "error" not in body, "host": host, "version": version, **body}
    return f"{MARK}{PROTOCOL} {json.dumps(whole)}\n".encode()


def answer_ok(result: Mapping[str, Any], *, host: str, version: str) -> bytes:
    return _answer({"result": dict(result)}, host, version)


def answer_error(error: BaseException, *, host: str, version: str) -> bytes:
    if not isinstance(error, OrberadError):
        code, message, extra = "error", f"internal error on {host}: {type(error).__name__}", {}
    else:
        code, message, extra = error.code, str(error), getattr(error, "extra", {})
        if isinstance(error, Ambiguous):
            extra = {"candidates": list(error.candidates)}
        elif isinstance(error, (Conflict, RateLimited)):
            name = "current" if isinstance(error, Conflict) else "retry_after"
            extra = {name: getattr(error, name)}
    return _answer({"error": {"code": code, "text": message, "extra": extra}}, host, version)


def parse_answer(out: bytes, *, host: str) -> dict[str, Any]:
    """The result of an answer. What precedes the marked line, such as a login banner, is
    ignored; an error answer is raised as the class it had on the other side."""
    decoded = out.decode(errors="replace")
    lines = [line for line in decoded.split("\n") if line.startswith(MARK)]
    if not lines:
        raise Garbled(f"{host} gave no answer: {text.one_line(redact.text(decoded[:200]), 200)}")
    number, _, body = lines[-1][len(MARK) :].partition(" ")
    if number != str(PROTOCOL):
        shown = text.one_line(number, 20)
        raise WrongVersion(
            f"{host} speaks node protocol {shown}, this machine {PROTOCOL}: update orberad on "
            f"{host}"
        )
    answer = _json(body)
    if not isinstance(answer, dict) or not isinstance(answer.get("ok"), bool):
        raise Garbled(f"{host} gave an answer that cannot be read")
    if not answer["ok"]:
        raise error_from(answer.get("error"), host=host)
    if not isinstance(answer.get("result"), dict):
        raise Garbled(f"{host} gave an answer without a result")
    return answer["result"]


def actor_to(actor: Actor | None) -> dict[str, Any] | None:
    if actor is None:
        return None
    sent = {
        "surface": actor.surface,
        "human": actor.human,
        "agent": actor.agent,
        "role": actor.role,
    }
    return sent | ({"hop": actor.hop} if actor.hop else {})


def _agent_ref(value: Any) -> bool:
    if value is None or value == "unknown":
        return True
    host, key = ids.parse_ref(value) if isinstance(value, str) else (None, "")
    return host is not None and ids.valid_host(host) and ids.valid_key(key)


def actor_from(payload: Mapping[str, Any]) -> Actor:
    """The actor as the sending machine states it. Anything doubtful can only look, and an agent
    is never a person."""
    via = f"node:{payload.get('from')}"
    data = payload.get("actor")
    if isinstance(data, Mapping):
        surface, human, agent = data.get("surface"), data.get("human"), data.get("agent")
        known = isinstance(surface, str) and (
            surface in SURFACES or _PLUGIN_SURFACE.fullmatch(surface) is not None
        )
        if known and isinstance(human, bool) and _agent_ref(agent):
            role = "owner" if data.get("role") == "owner" else "viewer"
            hop = data.get("hop")
            hop = hop if agent and type(hop) is int and 0 < hop <= 3 else 0  # stamp.MAX_HOPS
            human = human and agent is None
            return Actor(surface, human=human, agent=agent, via=via, role=role, hop=hop)
    return Actor("core", human=False, via=via, role="viewer")


def _extra(data: Mapping[str, Any]) -> dict[str, Any]:
    """Short plain values under plain keys; "code" and "text" are the error's own fields."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if len(out) < 10 and _EXTRA_KEY.fullmatch(key) and key not in ("code", "text"):
            if isinstance(value, str):
                out[key] = value[:200]
            elif value is None or isinstance(value, (int, float)):
                out[key] = value
    return out


def error_from(data: Any, *, host: str) -> OrberadError:
    """The error of an answer; what is not in the table is a plain OrberadError."""
    data = data if isinstance(data, Mapping) else {}
    code = str(data.get("code", ""))
    message = text.cap(text.one_line(redact.text(str(data.get("text", ""))), TEXT_MAX), TEXT_MAX)[0]
    extra = data.get("extra") if isinstance(data.get("extra"), Mapping) else {}
    try:
        if code == "not_found":
            return NotFound(message)
        if code == "ambiguous":
            found = extra.get("candidates", [])
            return Ambiguous(message, tuple(str(c)[:200] for c in found[:20]))
        if code == "conflict":
            current = extra["current"]
            if isinstance(current, bool) or not isinstance(current, (int, dict, type(None))):
                raise TypeError("a revision, a value or null")
            return Conflict(current, message)
        if code == "rate":
            return RateLimited(max(1, min(int(extra["retry_after"]), 86400)))
    except (KeyError, TypeError, ValueError, OverflowError):
        return OrberadError(f"{host}: {message}")
    if code in REFUSED_CODES:
        return Refused(code, message, **_extra(extra))
    plain = {"tmux": TmuxError, "harness": HarnessError, "version": WrongVersion}.get(code)
    return plain(message) if plain else OrberadError(f"{host}: {message}")
