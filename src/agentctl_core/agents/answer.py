"""Answer the permission prompt or question an agent is waiting on."""

from __future__ import annotations

import contextlib
import fcntl
import hmac
import os
from collections.abc import Iterator

from agentctl_core.agents import rails, records, taps
from agentctl_core.agents.shown import digest
from agentctl_core.harness import registry
from agentctl_core.harness.screen import same_label
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, Answer, Event, QuestionPart

MAX_LABEL = 80


def answer(
    ref: str | Agent,
    answer: Answer,
    *,
    actor: Actor,
    expect_since: str,
    shown: str | None = None,
    tap: taps.Tap | None = None,
) -> Agent:
    """A person answers what the agent asked when it entered `expect_since`. `shown` is the
    digest of what they were shown (agents.shown); a `tap` needs it, and is spent here."""
    if tap is None:
        return _answer(ref, answer, actor=actor, expect_since=expect_since, shown=shown)
    taps.take(tap)
    if shown is None:
        raise Refused("bad_request", "a tap must say what was shown")
    if tap.answer != answer or tap.digest != shown:
        raise Refused("human_only", "only a person can do this")
    return _answer(ref, answer, actor=actor, expect_since=expect_since, shown=shown, tap=tap)


def _answer(
    ref: str | Agent,
    answer: Answer,
    *,
    actor: Actor,
    expect_since: str,
    shown: str | None,
    tap: taps.Tap | None = None,
) -> Agent:
    rec = records.fetch(ref)
    rails.check(actor, "answer", rec, expect_since, tap=tap)
    _check_shown(rec, shown, tap)
    _check(rec, answer)
    harness = registry.get(rec.kind)
    if "answer" not in harness.caps:
        raise Refused("unsupported", f"{harness.label} prompts are answered in its terminal")
    ctx = records.context()
    with _lock(rec):
        rec = records.fetch(rec)
        rails.check(actor, "answer", rec, expect_since, tap=tap)  # a revoke before this wins
        _check_shown(rec, shown, tap)
        _check(rec, answer)
        harness.answer(rec, answer)
        state = "working"
        if rec.state == "waiting_input" and rec.question.kind == "screen" and not rec.task:
            state = "idle"
        try:
            ctx.store.set_state(
                rec.key, state, source=actor.surface, event="answer", expect_since=rec.state_since
            )
        except Refused as refused:  # the hooks moved on first
            if refused.code not in ("stale", "dead"):
                raise
    _journal(rec, answer, actor)
    return records.fetch(rec)


@contextlib.contextmanager
def _lock(rec: Agent) -> Iterator[None]:
    """One answer at a time is typed into an agent."""
    directory = records.context().paths.agent_run_dir(rec.key)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory / "answer.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("busy", "another answer is being typed") from None
        yield
    finally:
        os.close(fd)


def _check_shown(rec: Agent, shown: str | None, tap: taps.Tap | None) -> None:
    """The agent still asks what was shown; a tap also needs a prompt that was shown whole."""
    if shown is not None and not hmac.compare_digest(
        digest(rec).encode(), shown.encode("utf-8", "replace")
    ):
        raise Refused("stale", "the agent asks something else now")
    if tap is None:
        return
    if rec.state == "waiting_input" and rec.question and rec.question.kind == "screen":
        # what the program itself asks: whether it trusts a folder, how it is set up
        raise Refused("unsupported", "this menu is not answered from a chat; answer it on the page")
    if rec.state != "needs_permission":
        return
    if not (rec.permission and rec.permission.whole):
        text = "this prompt cannot be shown whole; answer it on the page"
        raise Refused("unsupported", text)
    if not rec.permission.options:
        raise Refused("stale", "its choices are not read yet")


def _check(rec: Agent, answer: Answer) -> None:
    if rec.state == "needs_permission":
        choice, label = answer.choice, answer.label
        if not choice or not choice.isdecimal() or not label:
            raise Refused("bad_request", "name the option: number and label")
        options = rec.permission.options if rec.permission else ()
        if options and not any(str(o.n) == choice and same_label(o.label, label) for o in options):
            raise Refused("stale", "that option is not offered")
    elif rec.state == "waiting_input" and rec.question:
        _check_parts({p.key: p for p in rec.question.parts}, answer.parts)
    else:
        raise Refused("stale", "the agent is not asking anything")


def _check_parts(parts: dict[str, QuestionPart], given: tuple) -> None:
    if not given:
        raise Refused("bad_request", "the question needs an answer")
    answered = set()
    for item in given:
        key = item.get("key") if isinstance(item, dict) else None
        if not isinstance(key, str) or key not in parts or key in answered:
            raise Refused("bad_request", f"no such question part: {key!r}")
        answered.add(key)
        _check_part(parts[key], item.get("values") or [], item.get("text") or "")
    missing = [key for key, part in parts.items() if part.required and key not in answered]
    if missing:
        raise Refused("bad_request", f"{missing[0]}: not answered")


def _check_part(part: QuestionPart, values: object, text: object) -> None:
    typed = part.custom or part.kind != "choice"
    known = [name for o in part.options for name in (o.label, o.value) if name]
    valid = isinstance(values, (list, tuple)) and isinstance(text, str)
    valid = valid and all(
        isinstance(v, str) and any(same_label(v, name) for name in known) for v in values
    )
    if valid:
        count = len(values) + bool(text.strip())
        least = 1 if part.required or not part.multi else 0
        valid = (typed or not text) and count >= least and (part.multi or count == 1)
    if not valid:
        choices = " ".join(f"{o.n}={o.label}" for o in part.options)
        more = " or type an answer" if typed else ""
        raise Refused("bad_request", f"{part.key}: choose one of {choices}{more}")


def _journal(rec: Agent, answer: Answer, actor: Actor) -> None:
    ctx = records.context()
    permission = rec.state == "needs_permission"
    what = "permission" if permission else "question"
    data = {"key": rec.key, "what": what, "surface": actor.surface}
    if permission:
        data["choice"] = answer.choice
        labels = [answer.label]
    else:
        labels = [v for p in answer.parts for v in (*(p.get("values") or ()), p.get("text")) if v]
    data["labels"] = [redact.text(label)[:MAX_LABEL] for label in labels]
    if actor.device:
        data["device"] = actor.device
    scope, ts = ids.ref(rec.host, rec.key), iso(clock=ctx.clock)
    ctx.journal.append(Event("agent.answered", data, scope=scope, origin=actor.surface, ts=ts))
