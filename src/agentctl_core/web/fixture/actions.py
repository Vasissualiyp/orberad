"""What agents do when told: start, the actions on one agent, and uploads."""

from __future__ import annotations

import contextlib
import hashlib
import mimetypes
import re
from collections.abc import Iterator, Mapping
from typing import Any

from agentctl_core.agents import rails
from agentctl_core.agents.send import clean_text
from agentctl_core.agents.stamp import STAMP
from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.text import safe_name
from agentctl_core.model import ids, state
from agentctl_core.model.types import MARK_STATES, Actor, Agent, Card, Mark, Project, StartSpec
from agentctl_core.web.backend import Upload
from agentctl_core.web.fixture import data
from agentctl_core.web.fixture.data import HOME, KIND_LABELS, LOCAL, key_of
from agentctl_core.web.fixture.groups import UNGROUPED
from agentctl_core.web.fixture.projects import MEMBERS_MAX
from agentctl_core.web.fixture.scenario import REPLY_AFTER
from agentctl_core.web.fixture.views import api, bad, owner_only

MAX_UPLOAD = 10 * 1024 * 1024
MAX_PROMPT = 100_000
_BATCH = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
_ACTIONS = ("send", "answer", "kill", "mark", "seen", "pin", "label", "name", "continue")
_ACTIONS += ("dismiss", "undismiss", "model")


def _text_arg(args: Mapping[str, Any], name: str, limit: int) -> str | None:
    value = args.get(name)
    if value is not None and not (isinstance(value, str) and len(value) <= limit):
        raise bad(f"{name} must be a text of at most {limit} characters, or nothing")
    return value


def _worktree(cwd: str, name: str) -> tuple[str, str, str]:
    """Where a new worktree of the repository holding `cwd` lies, the repository's name, and
    its branch. The folders under the source directory are the repositories here."""
    part = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:40]
    if not part:
        raise bad("not a worktree name")
    repo = next((r for r in data.DIRS[data.SRC] if f"{cwd}/".startswith(f"{data.SRC}/{r}/")), None)
    if repo is None:
        raise bad(f"{cwd} is not a git repository")
    return f"{data.SRC}/{repo}-wt-{part}", repo, f"agent/{part}"


class Actions:
    """Mixed into FixtureBackend, which holds the world and the helpers used here."""

    @api
    def start(self, spec: StartSpec) -> Card:
        return self._start(spec)

    def _start(self, spec: StartSpec) -> Card:
        rails.check(spec.actor, "start", None)
        rails.check_labels(spec)
        if spec.kind not in KIND_LABELS:
            raise NotFound(f"no harness {spec.kind!r}")
        host = spec.host or LOCAL
        self.need_host(host)
        self.check_model(spec.kind, spec.model)
        if spec.resume and "resume" not in data.KIND_CAPS[spec.kind]:
            raise Refused("unsupported", f"{spec.kind} cannot resume a session")
        if not spec.cwd.startswith(("/", "~")):
            raise bad("cwd must be an absolute path or start with ~")
        prompt = clean_text(spec.prompt) if spec.prompt else ""
        if len(prompt.encode()) > MAX_PROMPT:
            raise bad("the prompt is too long")
        cwd = spec.cwd.replace("~", HOME, 1).rstrip("/") or "/"
        folder, branch = cwd.rsplit("/", 1)[-1], ""
        if spec.worktree:
            if spec.resume:
                raise bad("a resumed session keeps its directory")
            cwd, folder, branch = _worktree(cwd, spec.worktree)
        joined = self._joinable(spec.join_project) if spec.join_project else None
        grouped = self._groupable(spec.group, joined) if spec.group else None
        now = iso(self.clock.now())
        key = key_of(self.next_number(), spec.kind)
        rec = Agent(
            key=key,
            session_id=spec.resume or f"session-{key}",
            host=host,
            kind=spec.kind,
            state="working",
            state_since=now,
            source=spec.actor.surface,
            cwd=cwd,
            project=folder,
            branch=branch,
            model=spec.model,
            name=spec.name,
            task=prompt.split("\n")[0][:80],
            last_prompt=prompt[:500],
            started_at=now,
            last_event_at=now,
            origin=spec.origin,
            refs=dict(spec.refs),
            spawned_by=spec.actor.agent,
            started_by=rails.started_by(spec.actor),
            x=dict(spec.x),
        )
        self.add(rec)
        if joined:
            self._join_started(joined, data.ref_of(rec))
        if grouped:
            self.apply_whole("set", lambda: self.world.assign.update({data.ref_of(rec): grouped}))
        if prompt:
            self.add_turn(key, "user", prompt)
            self.answer_later(key, prompt)
        else:
            run = self.new_run(key)
            self.later(REPLY_AFTER, "started", key, run, lambda: self.change(key, "idle"))
        return self.card(self.world.records[key])

    def _joinable(self, wanted: str) -> Project:
        """The project a start names, by id or else by a name only one project has."""
        projects = self.world.projects
        if wanted in projects:
            found = [projects[wanted]]
        else:
            found = [p for p in projects.values() if p.name.lower() == wanted.lower()]
        if not found:
            raise NotFound(f"no project {wanted!r}")
        if len(found) > 1:
            raise bad(f"several projects are named {wanted!r}: give the id")
        if len(found[0].members) >= MEMBERS_MAX:
            raise bad(f"a project holds at most {MEMBERS_MAX} agents")
        return found[0]

    def _groupable(self, wanted: str, joined: Project | None) -> str:
        """The group a start names; a project it joins has to lie in it."""
        group = self.group_of(wanted)
        if joined and joined.group != group.id:
            raise bad("the project lies in another group")
        return group.id

    def _join_started(self, project: Project, ref: str) -> None:
        """A new agent of a project is in the project's group too."""

        def change() -> None:
            self.join(project, [ref])
            if project.group != UNGROUPED:
                self.world.assign[ref] = project.group

        self.apply_whole("set", change)

    @api
    def act(self, ref: str, action: str, args: Mapping[str, Any], actor: Actor) -> dict[str, Any]:
        rec = self.find(ref)
        if action not in _ACTIONS:
            raise bad(f"unknown action {action!r}")
        if action in ("send", "answer", "kill", "continue", "model"):
            self.need_host(rec.host)
        extra = getattr(self, f"_act_{action}")(rec, args, actor) or {}
        return {"card": self.card(self.world.records[rec.key]), **extra}

    def _act_send(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> dict:
        rails.check(actor, "send", rec, args.get("expect_since"))
        text = args.get("text")
        if not isinstance(text, str):
            raise bad("text is required")
        text = clean_text(text)
        attachments = args.get("attachments") or []
        if not isinstance(attachments, (list, tuple)) or not all(
            isinstance(a, Mapping) and isinstance(a.get("rel"), str) for a in attachments
        ):
            raise bad("attachments must be a list of {rel, mime, bytes}")
        meta = {"attachments": [dict(a) for a in attachments]} if attachments else {}
        origin = self._sender(actor)
        self._deliver(rec, text, actor.surface, origin, meta)
        return {"sent": True}

    def _sender(self, actor: Actor) -> dict[str, Any]:
        """What agent.sent says of an agent that sends; nothing for a person."""
        with contextlib.suppress(NotFound):
            if actor.agent:
                ref = data.ref_of(self.find(actor.agent))
                return {"from": ref, "hop": max(actor.hop, 1)}
        return {}

    def _deliver(
        self, rec: Agent, text: str, surface: str, origin: dict[str, Any], meta: dict[str, Any]
    ) -> None:
        if rec.state == "needs_permission":
            raise Refused(
                "permission_pending", "the agent waits at a permission prompt; answer it first"
            )
        self.add_turn(rec.key, "user", text, meta=meta)
        self.change(rec.key, "working", event="send", last_prompt=text, last_user_at=self.stamp())
        said = {"text": redact.text(text)[:200], **origin}
        self.emit("agent.sent", {"key": rec.key, "surface": surface, **said}, rec)
        self.record_history("agent.sent", rec, said)
        self.answer_later(rec.key, text)

    @api
    def message(self, source: str, to: str) -> str:
        """One agent messages another (a control route of the fixture); the time of the event."""
        sender, rec = data.ref_of(self.find(source)), self.find(to)
        self.need_host(rec.host)
        text = f"{STAMP.format(ref=sender, hop=1)}\nThe parser tests pass. Please look at the docs."
        self._deliver(rec, text, "mcp", {"from": sender, "hop": 1}, {})
        return self.world.timeline[-1].ts

    def _act_answer(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> dict:
        rails.check(actor, "answer", rec, args.get("expect_since"))
        if rec.state == "needs_permission" and rec.permission is not None:
            reply = self._choose(rec, args.get("choice"))
        elif rec.state == "waiting_input" and rec.question is not None:
            reply = self._fill_in(rec, args.get("parts"))
        else:
            raise Refused("stale", "nothing is waiting for an answer", **self.stale_extra(rec))
        self.add_turn(rec.key, "user", reply)
        self.change(rec.key, "working", event="answer", last_user_at=self.stamp())
        self.answer_later(rec.key, reply)
        return {"answered": True}

    def _choose(self, rec: Agent, choice: Any) -> str:
        for option in rec.permission.options:
            if str(option.n) == choice:
                return option.label
        raise bad("choice must be the number of one of the options")

    def _fill_in(self, rec: Agent, given: Any) -> str:
        if not isinstance(given, (list, tuple)) or not all(isinstance(g, Mapping) for g in given):
            raise bad("parts must be a list of answers")
        answers = {g.get("key"): g for g in given}
        parts = {p.key: p for p in rec.question.parts}
        if set(answers) - set(parts):
            raise bad("an answer names no part of the question")
        said = []
        for key, part in parts.items():
            answer = answers.get(key) or {}
            values, typed = answer.get("values") or [], answer.get("text") or ""
            if not isinstance(values, (list, tuple)) or not isinstance(typed, str):
                raise bad(f"the answer to {key} has the wrong shape")
            if not values and not typed:
                if part.required:
                    raise bad(f"{key} needs an answer")
                continue
            labels = [o.label for o in part.options]
            if part.options and not part.custom and any(v not in labels for v in values):
                raise bad(f"{key} takes only the listed options")
            if not part.multi and len(values) > 1:
                raise bad(f"{key} takes one option")
            said.append(", ".join([*map(str, values), *([typed] if typed else [])]))
        return "; ".join(said)

    def _act_continue(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> dict:
        rails.check(actor, "send", rec)
        if rec.state != "limited":
            raise bad("the agent is not limited")
        self.add_turn(rec.key, "user", "continue")
        self.change(rec.key, "working", event="continue", last_user_at=self.stamp())
        self.answer_later(rec.key, "continue")
        return {}

    def _act_kill(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> dict:
        rails.check(actor, "kill", rec, args.get("expect_since"))
        sid = ids.sid(rec.host, rec.key)
        confirm = args.get("confirm_sid")
        resting = self.card(rec).word in ("done", "idle", "dead")
        if (confirm is None and not resting) or confirm not in (None, sid):
            raise Refused("confirm_required", "confirm by repeating the id of the agent", sid=sid)
        self.stop_family(rec)
        return {"killed": True}

    def stop_family(self, rec: Agent) -> None:
        family = [rec.key] + [r.key for r in self.world.records.values() if r.parent == rec.key]
        for key in family:
            if self.world.records[key].state != "dead":
                self.new_run(key)
                self.change(key, "dead", event="kill")

    def _act_dismiss(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "dismiss", rec, args.get("expect_since"))
        if state.word(rec) in state.ACTIVE:
            raise Refused("busy", "an active agent cannot be dismissed")
        self.change(rec.key, event="dismiss", dismissed_since=rec.state_since)

    def _act_undismiss(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "dismiss", rec)
        self.change(rec.key, event="undismiss", dismissed_since=None)

    def _act_model(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "model", rec)
        if "models" not in data.KIND_CAPS[rec.kind]:
            raise Refused("unsupported", f"{rec.kind} cannot switch its model")
        model = args.get("model")
        if not isinstance(model, str):
            raise bad("model is missing")
        self.check_model(rec.kind, model)
        self.change(rec.key, event="model", model=model)

    def _act_mark(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "mark", rec)
        wanted = args.get("state")
        if wanted is not None and wanted not in MARK_STATES:
            raise bad(f"state must be one of {', '.join(MARK_STATES)}, or nothing")
        mark = None if wanted is None else Mark(wanted, self.stamp(), rec.state, rec.state_since)
        self.change(rec.key, event="mark", mark=mark)

    def _act_seen(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> dict:
        rails.check(actor, "seen", rec)
        expect = args.get("expect_since")
        if expect is not None and expect != rec.state_since:
            return {"seen": False, "why": "the agent has moved on"}
        self.change(rec.key, event="seen", seen_at=self.stamp())
        return {"seen": True}

    def _act_pin(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "pin", rec)
        if not isinstance(args.get("pinned"), bool):
            raise bad("pinned must be true or false")
        self.change(rec.key, event="pin", pinned=args["pinned"])

    def _act_label(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "label", rec)
        self.change(rec.key, event="label", label=_text_arg(args, "label", 80))

    def _act_name(self, rec: Agent, args: Mapping[str, Any], actor: Actor) -> None:
        rails.check(actor, "name", rec)
        self.change(rec.key, event="name", name=_text_arg(args, "name", 40))

    # -- uploads

    @api
    def upload(  # noqa: PLR0917 - the frozen signature
        self,
        ref: str,
        name: str,
        chunks: Iterator[bytes],
        length: int,
        batch: str | None,
        actor: Actor,
    ) -> Upload:
        owner_only(actor)
        rec = self.find(ref)
        self.need_host(rec.host)
        rails.check(actor, "send", rec)
        if length > MAX_UPLOAD:
            raise bad("the file is larger than 10 MB")
        if batch is not None and not _BATCH.fullmatch(batch):
            raise bad("not a batch id")
        size = 0
        for chunk in chunks:
            size += len(chunk)
            if size > MAX_UPLOAD:
                raise bad("the file is larger than 10 MB")
        if size != length:
            raise bad("the upload is incomplete")
        name = safe_name(name)
        batch = batch or self._new_batch()
        rel = f".uploads/{batch}/{name}"
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return Upload(batch, name, rel, f"{rec.cwd}/{rel}", size, mime, True)

    def _new_batch(self) -> str:
        stamp = iso(self.clock.now())[:19].replace("-", "").replace(":", "").replace("T", "-")
        digest = hashlib.sha1(f"{self.seed}-{self.next_number()}".encode(), usedforsecurity=False)
        return f"{stamp}-{digest.hexdigest()[:6]}"
