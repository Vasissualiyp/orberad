"""Type a message into an agent."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from agentctl_core.agents import rails, records, stamp
from agentctl_core.harness import registry, screen
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, Event

MAX_TEXT = 100_000
JOURNAL_TEXT = 200
# `@<prefix>:<id>` of core.refs; web.refs expands them, agent.sent names those of the text as typed
REF_TOKEN = re.compile(r"(?<![\w@])@([a-z][a-z0-9-]{0,39}):([A-Za-z0-9_.:/-]{1,128})")
JOURNAL_REFS = 20
_ref_prefixes: set[str] = set()


def install_ref_prefixes(prefixes: Any) -> None:
    """The prefixes of core.refs, so that agent.sent can name the references a text holds."""
    _ref_prefixes.clear()
    _ref_prefixes.update(prefixes)


def refs_in(text: str) -> list[str]:
    """`<prefix>:<id>` of registered prefixes, in order, each once, at most JOURNAL_REFS."""
    found: dict[str, None] = {}
    for match in REF_TOKEN.finditer(text):
        if match.group(1) in _ref_prefixes:
            found[f"{match.group(1)}:{match.group(2)}"] = None
            if len(found) == JOURNAL_REFS:
                break
    return list(found)


def clean_text(text: str) -> str:
    """The text without control characters (an escape sequence could end a bracketed paste)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs"))
    if not text.strip():
        raise Refused("bad_request", "nothing to send")
    if len(text) > MAX_TEXT:
        raise Refused("bad_request", "text too long")
    return text


# Questions answered in a dialog on the screen, not by a message.
DIALOGS = frozenset({"claude", "screen", "form"})
PENDING, DIALOG_OPEN = "permission_pending", "the agent shows a menu or dialog; answer it first"
MENU_LINES = 60


def send(
    ref: str | Agent,
    text: str,
    *,
    actor: Actor,
    expect_since: str | None = None,
    enter: bool = True,
    force: bool = False,
    typed: str | None = None,
) -> Agent:
    """Send `text` as one message; with `enter=False` only type it. `typed` is the message as
    written, when `text` holds more (the data core.refs added): agent.sent takes its refs."""
    rec = records.fetch(ref)
    rails.check(actor, "send_force" if force else "send", rec, expect_since)
    text = clean_text(text)
    if rec.state == "needs_permission" and not force:
        raise Refused(
            "permission_pending", "the agent waits at a permission prompt; answer it first"
        )
    dialog = rec.question.kind if rec.state == "waiting_input" and rec.question else ""
    if dialog in DIALOGS and not force:
        raise Refused(PENDING, DIALOG_OPEN)  # its Enter would choose whatever is selected
    server = records.server_of(rec)
    pane = records.pane_of(server, rec)
    if pane is None:
        raise NotFound("pane is gone")
    if not force and _menu_shown(rec, server, pane.pane_id):
        raise Refused(PENDING, DIALOG_OPEN)
    origin = stamp.sender(actor)  # before the send: the sender may be the receiver
    if enter:
        registry.get(rec.kind).submit(rec, text)
        rec = _record_sent(rec, text, actor)
    else:
        server.send_text(pane.pane_id, text)
    _journal(rec, text, actor, origin, text if typed is None else typed)
    return rec


def _menu_shown(rec: Agent, server: Any, pane_id: str) -> bool:
    """A menu no hook told of (a missed hook, one drawn before the first): never typed into."""
    if "scrape" not in registry.get(rec.kind).caps:
        return False
    return screen.read_menu(server.capture(pane_id, lines=MENU_LINES).text) is not None


def _record_sent(before: Agent, text: str, actor: Actor) -> Agent:
    """Mark the agent working, unless its hooks or a kill have moved it on while we typed."""
    ctx = records.context()
    fields = {"last_prompt": text[:500], "last_user_at": iso(clock=ctx.clock)}
    if before.state != "needs_permission":
        try:
            return ctx.store.set_state(
                before.key,
                "working",
                source=actor.surface,
                event="send",
                fields=fields,
                expect_since=before.state_since,
            )
        except Refused as refused:
            if refused.code not in ("stale", "dead"):
                raise
    return ctx.store.set_fields(before.key, fields, source=actor.surface)


def _journal(rec: Agent, text: str, actor: Actor, origin: dict[str, object], typed: str) -> None:
    ctx = records.context()
    cut = redact.text(text)[:JOURNAL_TEXT]
    data = {"key": rec.key, "text": cut, "surface": actor.surface, **origin}
    if actor.device:
        data["device"] = actor.device
    if refs := refs_in(typed):
        data["refs"] = refs
    ctx.journal.append(
        Event(
            "agent.sent",
            data,
            scope=ids.ref(rec.host, rec.key),
            origin=actor.surface,
            ts=iso(clock=ctx.clock),
        )
    )
