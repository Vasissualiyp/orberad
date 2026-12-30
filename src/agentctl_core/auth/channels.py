"""Person channels: a plugin's own chat through which the owner reads and answers prompts.

A linked chat is a device without a token. `Channel` is the handle a plugin gets for one channel
of its own; the answering happens in here, and no person's `Actor` leaves it or comes in. Plugins
run in this process, so this holds against agents, other processes and mistakes, not against a
malicious plugin.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import CHANNEL
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.links import LinkStore
from agentctl_core.auth.pairing import DEFAULT_NAME, Pairing
from agentctl_core.kernel import plugincode
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.model.types import Actor, Agent, Answer, Event, Prompt

if TYPE_CHECKING:
    from agentctl_core.auth.types import Device, PairCode
    from agentctl_core.kernel.clock import Clock
    from agentctl_core.kernel.config import Config
    from agentctl_core.kernel.journal import Journal
    from agentctl_core.kernel.paths import Paths

SUBJECT_MAX = 200
CODES_MAX = 3  # codes of one channel waiting at once
MAX_FAILS = 10  # wrong codes in a chat before its channel is locked


def pairing_for(paths: Paths, channel: str, clock: Clock | None = None) -> Pairing:
    """The codes of one channel: they pair no browser, and no browser code links a chat."""
    return Pairing(paths, clock=clock, kind=channel, max_fails=MAX_FAILS)


def answers_allowed(config: Config, channel: str) -> bool:
    """Whether the owner listed the channel in the config files (`[agents] answer_from`)."""
    return channel in config.get("agents.answer_from", [])


class PromptChanged(Refused):
    """The answer was for something the agent no longer asks; `prompt` is what it asks now."""

    def __init__(self, text: str, prompt: Prompt | None) -> None:
        super().__init__("stale", text)
        self.prompt = prompt


@dataclass(frozen=True)
class Ports:
    """What a channel needs that only other packages have; web.persons fills it."""

    paths: Paths
    config: Config  # as the config files say it, never settings.json
    clock: Clock
    journal: Journal
    server: bool  # this process is the web server: no command line
    cli_actor: Callable[[], Actor]
    find: Callable[[str], str]  # ref text -> "host/key"
    prompt: Callable[[str], Prompt | None]
    mint: Callable[..., Any]  # agents.taps.mint
    done: Callable[[Any], None]  # agents.taps.done
    answer: Callable[..., Agent]  # hosts.route.answer


class Channel:
    """The handle of one channel. Its public methods are the whole of what a plugin may do."""

    def __init__(self, owner: str, channel: str, ports: Ports) -> None:
        self._owner, self._channel, self._ports = owner, channel, ports
        self._method = CHANNEL + channel
        self._pairing = pairing_for(ports.paths, channel, ports.clock)
        self._sessions = LinkStore(
            ports.paths, config=ports.config, clock=ports.clock, journal=ports.journal
        )
        self._audit = Audit(ports.paths, clock=ports.clock)

    def _guard(self) -> None:
        """A handle that another plugin found does nothing for it."""
        if plugincode.acting(f"plugin:{self._owner}") - {self._owner}:
            raise Refused("human_only", "another plugin's code asks")

    def _note(
        self,
        action: str,
        *,
        device: str | None = None,
        target: str | None = None,
        code: str | None = None,
    ) -> None:
        actor = Actor(f"plugin:{self._owner}", device=device)
        result = "denied" if code else "ok"
        target = target or device or self._channel
        self._audit.write(action, result=result, actor=actor, target=target, code=code)

    # -- linking -------------------------------------------------------------------------------

    def code(self, name: str = "") -> PairCode:
        """A code made on the command line: the chat it links can read and write, never answer."""
        self._guard()
        if self._ports.server:
            raise Refused("human_only", "make the code on the command line or the Devices page")
        if self._ports.cli_actor().agent is not None:
            raise Refused("inside_agent", "an agent cannot link a chat; ask the person")
        code = self._pairing.create(name=name, limit=CODES_MAX)
        self._note("channel.code")
        return code

    def waiting(self) -> bool:
        """Whether a code of this channel can still be used."""
        self._guard()
        return self._pairing.status()["outstanding"] > 0

    def redeem(self, code: str, subject: str, name: str) -> Device | None:
        """Link the chat `subject`. None for every code that does not serve, alike."""
        self._guard()
        usable = isinstance(subject, str) and 0 < len(subject) <= SUBJECT_MAX
        if not (usable and subject.isprintable()):
            raise Refused("bad_request", "a subject is 1 to 200 printable characters")
        grant = self._pairing.redeem(code)
        device = None
        if grant is not None:
            given = name if grant.name == DEFAULT_NAME else grant.name
            device = self._sessions.link(
                self._channel,
                subject,
                name=given,
                answers=grant.by is not None,
                by=grant.by,
            )
        if device is None:
            self._note("channel.refused", code="bad_code")
            data = {"channel": self._channel}
            self._ports.journal.append(Event("device.refused", data, origin="core"))
            return None
        self._note("channel.link", device=device.id)
        return device

    def links(self) -> tuple[Device, ...]:
        self._guard()
        return tuple(d for d in self._sessions.devices() if d.method == self._method)

    def seen(self, device_id: str, subject: str) -> Device | None:
        """The chat was used by its person: keeps the link from going idle."""
        self._guard()
        return self._sessions.use(device_id, method=self._method, subject=subject)

    def linked(self, device_id: str, subject: str) -> bool:
        """Whether the link holds for this chat; nothing is written."""
        self._guard()
        return self._sessions.fresh(device_id, method=self._method, subject=subject) is not None

    def unlink(self, device_id: str) -> None:
        self._guard()
        if not any(d.id == device_id for d in self.links()):
            raise NotFound("no such linked chat")
        self._sessions.revoke(device_id, reason="unlinked")
        self._note("channel.unlink", device=device_id)

    # -- answering -----------------------------------------------------------------------------

    def may_answer(self, device_id: str) -> str:
        """ "" when the chat may answer, else why it may not."""
        self._guard()
        return self._why_not(device_id)

    def _why_not(self, device_id: str, subject: str | None = None) -> str:
        if not answers_allowed(self._ports.config, self._channel):
            return "the config does not list this channel in [agents] answer_from"
        device = self._sessions.fresh(device_id, method=self._method, subject=subject)
        if device is None:
            return "this chat is not linked"
        if device.x.get("answers") is not True:
            return "this chat was linked from the command line, so it cannot answer"
        return ""

    def prompt(self, ref: str) -> Prompt | None:
        """What the agent waits for now, wherever it runs; None: nothing."""
        self._guard()
        return self._ports.prompt(ref)

    def answer(
        self,
        device_id: str,
        subject: str,
        ref: str,
        *,
        shown: str,
        expect_since: str,
        choice: str | None = None,
        label: str = "",
        parts: Sequence[dict] = (),
    ) -> Agent:
        """The person of the chat answers what they were shown (`shown` is its digest)."""
        self._guard()
        inside = self._ports.cli_actor().agent
        surface = f"plugin:{self._owner}"
        actor = Actor(surface, human=False, agent=inside, device=device_id, role="owner")
        target = None
        try:
            if not isinstance(shown, str) or not isinstance(subject, str):
                raise Refused("bad_request", "say which chat answers what was shown")
            if why := self._why_not(device_id, subject):
                raise Refused("human_only", why)
            target = self._ports.find(ref)
            answer = Answer(choice=choice, label=label, parts=tuple(dict(p) for p in parts))
            tap = self._ports.mint(
                self._channel,
                target,
                shown,
                answer,
                lambda: not self._why_not(device_id, subject),
            )
            try:
                record = self._ports.answer(
                    target, answer, actor=actor, expect_since=expect_since, shown=shown, tap=tap
                )
            finally:
                self._ports.done(tap)
        except ActlError as error:
            self._audit.write(
                "agent.answer", result="error", actor=actor, target=target, code=error.code
            )
            if error.code != "stale":
                raise
            raise PromptChanged(str(error), self._prompt_now(ref)) from None
        self._audit.write("agent.answer", result="ok", actor=actor, target=target)
        self.seen(device_id, subject)  # a refused answer does not keep an idle link
        return record

    def _prompt_now(self, ref: str) -> Prompt | None:
        try:
            return self._ports.prompt(ref)
        except ActlError:
            return None
