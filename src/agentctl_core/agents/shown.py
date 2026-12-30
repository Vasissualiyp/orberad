"""What an agent waits for, as a person is shown it, and the digest that binds an answer to it."""

from __future__ import annotations

import hashlib
import json

from agentctl_core.model import ids
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Agent, Permission, Prompt, Question


def _asked(rec: Agent) -> Permission | Question | None:
    if rec.state == "needs_permission":
        return rec.permission
    if rec.state == "waiting_input" and rec.question and rec.question.parts:
        return rec.question
    return None


def digest(rec: Agent) -> str:
    """Of the record as stored: any change of text, input, options, id or since changes it."""
    asked = _asked(rec)
    ref = ids.ref(rec.host, rec.key)
    body = [1, ref, rec.state, rec.state_since, None if asked is None else to_dict(asked)]
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def prompt(rec: Agent) -> Prompt | None:
    """None when the agent asks nothing that can be answered."""
    asked = _asked(rec)
    if asked is None:
        return None
    permission = asked if isinstance(asked, Permission) else None
    menu = isinstance(asked, Question) and asked.kind == "screen"
    return Prompt(
        ref=ids.ref(rec.host, rec.key),
        name=rec.name or ids.sid(rec.host, rec.key),
        kind="permission" if permission else "screen" if menu else "question",
        since=rec.state_since,
        text=permission.text if permission else asked.title,
        input=permission.input if permission else "",
        options=permission.options if permission else (),
        parts=() if permission else asked.parts,
        whole=bool(permission and permission.whole),
        digest=digest(rec),
    )
