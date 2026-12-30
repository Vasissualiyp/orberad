"""What Claude Code and Codex share: the hook rules that are the same for both, the rules that read
their terminal for what hooks cannot say, and answering their menus by the screen. Harness packages
never import each other; their common rules live here once."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.harness import screen
from agentctl_core.kernel import clock as clocks
from agentctl_core.kernel import redact
from agentctl_core.kernel import text as texts
from agentctl_core.kernel.clock import Clock
from agentctl_core.kernel.errors import HarnessError, Refused, TmuxError
from agentctl_core.model.state import ENDED
from agentctl_core.model.types import (
    Agent,
    Answer,
    Option,
    Patch,
    Permission,
    Question,
    QuestionPart,
)
from agentctl_core.tmux import server as tmux

DRAWN_S = 3.0  # a hook fires before its dialog is on the screen
# Harnesses whose hooks never name a transcript file and that show nothing before their first hook.
NO_EARLY_DIALOG = frozenset({"opencode"})
PERSON_EXIT = frozenset({"prompt_input_exit"})  # Claude's /exit; others are not verified

ID_CAP, PATH_CAP, PROMPT_CAP = 200, 4096, 500
INPUT_CAP = 6000  # characters of Permission.input
INPUT_READ = 2 * INPUT_CAP  # of a longer input: enough to redact what stands at the cap

Want = Callable[[screen.Menu], bool]
Handler = Callable[[str, Mapping[str, Any], "Agent | None"], "Patch | None"]


def clean(value: Any, limit: int) -> str:
    """A capped string that can always be written as UTF-8."""
    return texts.cap(value, limit)[0].encode("utf-8", "replace").decode("utf-8")


def string(payload: Mapping[str, Any], name: str, limit: int) -> str:
    value = payload.get(name)
    return clean(value, limit) if isinstance(value, str) else ""


def _compact(value: Any) -> Iterator[str]:
    """Compact JSON piece by piece, so that a reader can stop; a long string is cut."""
    if isinstance(value, Mapping):
        for number, (key, item) in enumerate(value.items()):
            yield "," if number else "{"
            yield json.dumps(str(key)[:INPUT_READ], ensure_ascii=False) + ":"
            yield from _compact(item)
        yield "}" if value else "{}"
    elif isinstance(value, (list, tuple)):
        for number, item in enumerate(value):
            yield "," if number else "["
            yield from _compact(item)
        yield "]" if value else "[]"
    else:
        short = value[:INPUT_READ] if isinstance(value, str) else value
        yield json.dumps(short, ensure_ascii=False, default=str)


def _lines(tool_input: Mapping[Any, Any], shown: Callable[[Any, str], bool]) -> Iterator[str]:
    """The pieces of `key: value` lines, without the value that is `shown` already."""
    before = ""
    for key, given in tool_input.items():
        value = given[:INPUT_READ] if isinstance(given, str) else None
        if value is not None and shown(key, value):
            continue
        yield f"{before}{str(key)[:INPUT_READ]}: "
        yield from _compact(given) if value is None else (value,)
        before = "\n"


def approval(name: Any, tool_input: Any, text: str, used: str = "") -> dict[str, Any]:
    """`input` and `whole` of a Permission of the tool `name` (contract 5.1). `text` is what the
    record shows; `used` is the key of the value it was made of, left out of `input` only when
    `text` holds all of it. An input that is not known gives neither: not whole, as is one that
    redaction changed (what it hides may be a command). The record store looks at `text` too.
    Of a huge input no more than INPUT_READ characters are read: a hook must stay fast."""
    if not isinstance(tool_input, Mapping):
        return {}
    named = isinstance(name, str) and 0 < len(name) <= ID_CAP and texts.visible(name) == name

    def shown(key: Any, value: str) -> bool:
        return (
            named and key == used and text == f"{name}: {value}" and texts.visible(value) == value
        )

    read, size = [], 0
    try:
        for piece in _lines(tool_input, shown):
            read.append(piece)
            size += len(piece)
            if size > INPUT_READ:
                break
    except (TypeError, ValueError, RecursionError):
        return {}
    plain = texts.visible("".join(read)[:INPUT_READ])
    safe = redact.text(plain)
    kept, cut = texts.cap(safe, INPUT_CAP)
    return {"input": clean(kept, INPUT_CAP), "whole": named and not cut and safe == plain}


def call_hash(tool: str, tool_input: Any) -> str:
    """Names one tool call across its hooks, which carry no id in common. A description is left
    out: Codex's PermissionRequest has one that its PreToolUse lacks."""
    if isinstance(tool_input, Mapping):
        tool_input = {k: v for k, v in tool_input.items() if k != "description"}
    raw = tool + "\0" + json.dumps(tool_input, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]  # noqa: S324


def map_event(
    handlers: Mapping[str, Handler], event: str, payload: Mapping[str, Any], rec: Agent | None
) -> Patch | None:
    """The handler's patch plus the model the payload names. Never raises: a payload that makes no
    sense gives None."""
    try:
        handler = handlers.get(event)
        if handler is None or not isinstance(payload, Mapping) or not payload:
            return None
        found = handler(event, payload, rec)
        model = string(payload, "model", ID_CAP)
        if found is not None and model and model != "<synthetic>":
            found = replace(found, fields={**found.fields, "model": model})
        return found
    except Exception:  # a hook must never fail because of what the harness sent
        return None


def session_start(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    fields = {}
    for name, limit in (("session_id", ID_CAP), ("transcript_path", PATH_CAP), ("cwd", PATH_CAP)):
        if value := string(payload, name, limit):
            fields[name] = value
    # A dead record whose session is used again comes back. The first start of a program does not
    # count: its hook runs in the background and may arrive after the agent was killed.
    if rec is not None and rec.state == "dead" and payload.get("source") != "startup":
        return Patch(event, state="idle", fields={**fields, ENDED: None}, reviving=True)
    return Patch(event, fields=fields)


def prompt(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch:
    fields = {"last_user_at": clocks.iso()}
    if said := string(payload, "prompt", PROMPT_CAP):
        fields["last_prompt"] = said
    return Patch(event, state="working", fields=fields)


def session_end(event: str, payload: Mapping[str, Any], rec: Agent | None) -> Patch | None:
    # /clear and /resume end the session, not the program; a SessionStart follows, or came first.
    if payload.get("reason") in ("clear", "resume"):
        return None
    # a person ended it (/exit): not something to bring back after a reboot
    if payload.get("reason") in PERSON_EXIT:
        return Patch(event, state="dead", fields={ENDED: "person"})
    return Patch(event, state="dead")


def hooked(rec: Agent) -> bool:
    """Whether a hook has reported for the record. Claude and Codex name the transcript in their
    first hook (a resumed agent has its session id from the start, so that proves nothing)."""
    return rec.transcript_path is not None or rec.kind in NO_EARLY_DIALOG


def permission_options(menu: screen.Menu) -> tuple[Option, ...]:
    return tuple(
        Option(n=e.n or i + 1, label=e.label, description=e.description)
        for i, e in enumerate(menu.entries)
    )


def screen_question(menu: screen.Menu, *, qid: str, text: str = "") -> Question:
    """A menu read off the terminal, as a question a person can answer."""
    shown = text or menu.title or "The agent shows a menu"
    options = permission_options(menu)
    part = QuestionPart(key="q0", text=shown, options=options, multi=False, custom=False)
    return Question(kind="screen", id=qid, title=text or menu.title, parts=(part,))


def patch(state: str | None = None, **fields: object) -> Patch:
    return Patch("scrape", state=state, fields=fields)


def problem(kind: str, text: str, rec: Agent, now: float) -> Patch | None:
    """A usage limit or an expired login in the last lines of the screen."""
    limit = screen.limit_of(kind, text, now)
    if limit is not None and rec.state != "limited":
        return patch("limited", limit=limit, attention=limit.text)
    if rec.state != "error" and screen.auth_error(kind, text):
        return patch("error", error_kind="auth", attention=screen.attention_line(screen.tail(text)))
    return None


def scrape(
    kind: str, label: str, text: str, rec: Agent, *, now: float,
    qid: Callable[[screen.Menu], str], width: int | None = None,
) -> Patch | None:  # fmt: skip
    """Limits, login, a dialog before the first hook, a screen menu that closed, a prompt answered
    in the terminal, and the options of a permission menu. First match wins; None otherwise."""
    found = problem(kind, text, rec, now)
    if found is not None:
        return found
    menu = screen.read_menu(text, width=width)
    asked = rec.question.kind if rec.state == "waiting_input" and rec.question else ""
    if not hooked(rec) and menu is not None:
        question = screen_question(menu, qid=qid(menu))
        if asked == "screen" and rec.question == question:
            return None
        attention = texts.one_line(f"{label} asks: {question.parts[0].text}", 500)
        return patch("waiting_input", question=question, attention=attention)
    if asked == "screen":
        labels = [o.label for part in rec.question.parts for o in part.options]
        closed = menu is None or any(menu.find(name) is None for name in labels)
        return patch("working" if rec.task else "idle") if closed else None
    if rec.state != "needs_permission" and asked != "claude":  # codex questions have no dialog
        return None
    if menu is None:  # answered or dismissed by hand: no hook says so
        if now - clocks.parse(rec.state_since) <= DRAWN_S:
            return None
        if screen.spinner(text, kind):
            return patch("working")
        return patch("idle") if screen.idle_prompt(text, kind) else None
    if rec.state == "needs_permission" and not (rec.permission and rec.permission.options):
        permission = rec.permission or Permission(text=rec.attention)
        return patch(permission=replace(permission, options=permission_options(menu)))
    return None


def type_in(rec: Agent, text: str, clock: Clock, pause: float = 0.3) -> None:
    """Type or paste `text` into the agent's prompt; one Enter sends it."""
    if rec.tmux is None or not rec.tmux.pane_id:
        raise TmuxError("the agent has no pane")
    server = tmux.server_for(rec)
    server.send_text(rec.tmux.pane_id, text)
    clock.sleep(pause)
    server.send_keys(rec.tmux.pane_id, "Enter")


def driver(rec: Agent, clock: Clock) -> screen.Driver:
    if rec.tmux is None or not rec.tmux.pane_id:
        raise TmuxError("the agent has no pane")
    return screen.Driver(tmux.server_for(rec), rec.tmux.pane_id, clock=clock)


def shows(labels: list[str]) -> Want:
    return lambda menu: all(menu.find(label) is not None for label in labels)


def taken(drive: screen.Driver, menu: screen.Menu, label: str) -> None:
    if not drive.gone(menu):
        raise HarnessError(f"the answer did not take; {label} still asks")


def answer_menu(rec: Agent, ans: Answer, clock: Clock, label: str) -> bool:
    """A permission prompt or a screen menu, chosen by number and label as displayed; False when
    the record asks something else."""
    if rec.state == "needs_permission":
        choice = str(ans.choice or "")
        if not choice.isdecimal() or not ans.label:
            raise Refused("bad_request", "name the option: number and label")
        number = int(choice)

        def offered(menu: screen.Menu) -> bool:
            return menu.find(ans.label, number) is not None

        drive = driver(rec, clock)
        taken(drive, drive.choose(ans.label, offered, number), label)
        return True
    question = rec.question if rec.state == "waiting_input" else None
    if question is None or question.kind != "screen":
        return False
    values = ans.parts[0].get("values") if ans.parts else None
    if not values:
        raise Refused("bad_request", "name the option to choose")
    drive = driver(rec, clock)
    menu = drive.choose(str(values[0]), shows([o.label for o in question.parts[0].options]))
    taken(drive, menu, label)
    return True
