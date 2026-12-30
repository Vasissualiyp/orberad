"""Requests to the running opencode, answered in its own process by our plugin.

One JSON file per request in the agent's run directory, written by rename; the plugin takes it
away, does it and writes the reply beside it. No key presses and no server password.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentctl_core.harness.opencode.launch import INBOX, REPLIES
from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Agent, Answer, QuestionPart

POLL_S = 0.1
TAKEN_WAIT_S = 2.0  # more time once the plugin has taken the request
NOT_TAKEN = "opencode did not take the answer (is the agent running?)"


def _run_dir(rec: Agent) -> Path:
    """The record's run directory, only when it lies in our state."""
    root = Paths.from_env().run_dir.resolve()
    if not rec.run_dir or root not in Path(rec.run_dir).resolve().parents:
        raise HarnessError("the agent has no run directory of this program")
    return Path(rec.run_dir)


def _wait(path: Path, seconds: float, clock: Clock) -> dict[str, Any] | None:
    deadline = clock.monotonic() + seconds
    while True:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            if clock.monotonic() >= deadline:
                return None
            clock.sleep(POLL_S)
            continue
        path.unlink(missing_ok=True)
        try:
            reply = json.loads(raw)
        except ValueError:
            reply = None
        return reply if isinstance(reply, dict) else {"error": "opencode sent an unreadable reply"}


def request(
    rec: Agent,
    op: str,
    args: Mapping[str, Any],
    *,
    timeout: float = 3.0,
    clock: Clock | None = None,
) -> None:
    clock = clock or SystemClock()
    run_dir = _run_dir(rec)
    name = uuid.uuid4().hex
    target = run_dir / INBOX / f"{name}.json"
    reply_path = run_dir / REPLIES / f"{name}.json"
    body = json.dumps({"id": name, "op": op, "args": dict(args)}).encode()
    try:
        temporary = target.with_name(target.name + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
        os.rename(temporary, target)
        reply = _wait(reply_path, timeout, clock)
        if reply is None:
            try:
                target.unlink()
            except FileNotFoundError:  # taken: the reply may still come
                reply = _wait(reply_path, TAKEN_WAIT_S, clock)
    except OSError as error:
        raise HarnessError(f"cannot reach opencode: {error.strerror}") from None
    if reply is None:
        raise HarnessError(NOT_TAKEN)
    if reply.get("ok") is not True:
        raise HarnessError(str(reply.get("error") or "opencode refused the answer")[:300])


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def _value(part: QuestionPart, chosen: str) -> str:
    """The option value for a label (or a value) the person chose."""
    for option in part.options:
        if _same(option.label, chosen) or option.value == chosen:
            return option.value
    raise Refused("stale", f"{part.key}: that option is not offered")


def _field(part: QuestionPart, given: Mapping[str, Any]) -> Any:
    """What one form field is answered with; None leaves an optional field out."""
    typed = str(given.get("text") or "")
    values = [_value(part, str(v)) if part.options else str(v) for v in given.get("values") or ()]
    if typed:
        values.append(typed)
    if not values:
        return None
    if part.multi:
        return values
    if part.kind == "number":
        try:
            number = float(values[0])
            return int(number) if number.is_integer() else number
        except ValueError:
            raise Refused("bad_request", f"{part.key}: not a number") from None
    return values[0]


def _target(rec: Agent, ident: str) -> tuple[str, str]:
    """(session, request id): a subagent's request names its own session, `<session>/<id>`."""
    session, _, request = ident.rpartition("/")
    return session or str(rec.session_id or ""), request


def answer(rec: Agent, ans: Answer, *, clock: Clock) -> None:
    question, permission = rec.question, rec.permission
    if rec.state == "needs_permission" and permission is not None:
        for option in permission.options:
            if str(option.n) == ans.choice and _same(option.label, ans.label):
                session, request_id = _target(rec, permission.id)
                args = {"sessionID": session, "requestID": request_id, "decision": option.value}
                request(rec, "permission.reply", args, clock=clock)
                return
        raise Refused("stale", "that option is not offered")
    if rec.state == "waiting_input" and question is not None:
        if question.kind == "screen":
            raise Refused("unsupported", "answer this one in the terminal")
        if question.kind == "form":
            given = {p.get("key"): p for p in ans.parts}
            fields = {p.key: _field(p, given.get(p.key, {})) for p in question.parts}
            session, form_id = _target(rec, question.id)
            args = {
                "sessionID": session,
                "formID": form_id,
                "answer": {key: value for key, value in fields.items() if value is not None},
            }
            request(rec, "session.form.reply", args, clock=clock)
            return
    raise Refused("stale", "the agent is not asking anything")
