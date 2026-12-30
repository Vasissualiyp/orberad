"""Handoff, duplicate, revive and delete in the made-up fleet."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agentctl_core.agents import rails
from agentctl_core.agents.send import clean_text
from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import (
    Actor,
    Agent,
    Card,
    DeleteResult,
    DuplicateSpec,
    HandoffPreview,
    HandoffSpec,
    Mark,
    Session,
    StartSpec,
    TranscriptSize,
)
from agentctl_core.web.fixture import data
from agentctl_core.web.fixture.views import api, bad, owner_only

NOTE_MAX = 4000
FEATURES = (
    "answer",
    "delete",
    "duplicate",
    "fit",
    "groups",
    "handoff",
    "hosts",
    "model_switch",
    "notify",
    "outbox",
    "plugins",
    "revive",
    "search",
    "sessions",
    "settings",
    "timeline",
    "uploads",
    "workspaces",
)


class Lifecycle:
    """Mixed into FixtureBackend, which holds the world and the helpers used here."""

    @api
    def features(self) -> dict[str, bool]:
        return dict.fromkeys(FEATURES, True)

    def _source(self, ref: str, action: str, expect: str | None, actor: Actor) -> Agent:
        owner_only(actor)
        rec = self.find(ref)
        self.need_host(rec.host)
        rails.check(actor, action, rec, expect)
        return rec

    def check_model(self, kind: str, model: str | None) -> None:
        """Only a denied model is refused: the list need not hold every model there is."""
        if any(m.id == model and m.denied for m in data.MODELS.get(kind, ())):
            raise Refused("denied_model", f"{model} is not allowed here")

    def _target(self, rec: Agent, spec: HandoffSpec) -> dict[str, Any]:
        kind = spec.kind or ("codex" if rec.kind == "claude" else "claude")
        if kind not in data.KIND_LABELS:
            raise NotFound(f"no harness {kind!r}")
        self.check_model(kind, spec.model)
        host = spec.host or rec.host
        self.need_host(host)
        return {"kind": kind, "model": spec.model, "host": host, "cwd": spec.cwd or rec.cwd}

    def _brief(self, rec: Agent) -> str:
        asked = [t.text for t in self.rows[rec.key].turns if t.role == "user"]
        lines = [
            f"# Handoff from {rec.kind} {ids.sid(rec.host, rec.key)}",
            "",
            f"Directory: `{rec.cwd}` · state: {rec.state}",
            "",
            "## Original task",
            "",
            asked[0] if asked else rec.task,
            "",
            "## Its last message",
            "",
            rec.last_output,
        ]
        return redact.text("\n".join(lines))

    @api
    def handoff_preview(self, ref: str, spec: HandoffSpec, actor: Actor) -> HandoffPreview:
        rec = self._source(ref, "handoff", spec.expect_since, actor)
        turns = self.rows[rec.key].turns if spec.transcript else []
        size = TranscriptSize(len(turns), sum(len(t.text.encode()) for t in turns), 0, "fake")
        waiting = rec.state in ("needs_permission", "waiting_input")
        card = self.card(rec)
        return HandoffPreview(
            card.ref,
            kinds=tuple(data.KIND_LABELS),
            hosts=tuple(name for name, up in self.host_up.items() if up),
            defaults=self._target(rec, spec),
            brief=self._brief(rec),
            transcript=size,
            warnings=("the agent waits for an answer that was not given",) if waiting else (),
            group_id=card.group_id,
            project_id=card.project_id,
        )

    def _successor(self, rec: Agent, spec: StartSpec) -> Agent:
        """Start an agent where `rec` belongs: its group and its project."""
        new = self.world.records[self._start(spec).key]
        card, ref = self.card(rec), data.ref_of(new)
        if card.group_id or card.project_id:

            def change() -> None:
                if card.project_id:
                    self.join(self.world.projects[card.project_id], [ref])
                if card.group_id:
                    self.world.assign[ref] = card.group_id

            self.apply_whole("set", change)
        return new

    @api
    def handoff(self, ref: str, spec: HandoffSpec, actor: Actor) -> dict[str, Any]:
        rec = self._source(ref, "handoff", spec.expect_since, actor)
        if len(spec.note) > NOTE_MAX:
            raise bad(f"note is longer than {NOTE_MAX} characters")
        target = self._target(rec, spec)
        if spec.mark_old:  # everything is checked before anything starts
            rails.check(actor, "mark", rec)
        if spec.close_source and rec.state != "dead":
            rails.check(actor, "kill", rec)
        sid = ids.sid(rec.host, rec.key)
        having = "with" if spec.transcript else "without"
        prompt = f"Handoff: continue the work of {rec.kind} agent {sid}, {having} its conversation."
        if spec.note:
            prompt += f"\n\n{clean_text(spec.note)}"
        start = StartSpec(actor=actor, prompt=prompt, origin="web", **target)
        new = self._successor(rec, start)
        number = f"ho-{self.next_number()}"
        link = {"ref": data.ref_of(rec), "sid": sid, "id": number, "kind": rec.kind}
        self.change(new.key, event="handoff", handoff_from=link)
        link = {"ref": data.ref_of(new), "sid": ids.sid(new.host, new.key), "id": number}
        link["kind"] = new.kind
        changes: dict[str, Any] = {"handoff_to": (*rec.handoff_to, link)}
        old = self.world.records[rec.key]
        if spec.mark_old:
            changes["mark"] = Mark(spec.mark_old, self.stamp(), old.state, old.state_since)
        self.change(rec.key, event="handoff", **changes)
        if spec.close_source and rec.state != "dead":
            self.stop_family(rec)
        return {
            "card": self.card(self.world.records[new.key]),
            "from": self.card(self.world.records[rec.key]),
        }

    @api
    def duplicate(self, ref: str, spec: DuplicateSpec, actor: Actor) -> Card:
        rec = self._source(ref, "duplicate", spec.expect_since, actor)
        self.check_model(rec.kind, spec.model)
        start = StartSpec(
            kind=rec.kind,
            cwd=spec.cwd or rec.cwd,
            actor=actor,
            prompt=spec.prompt,
            host=spec.host or rec.host,
            model=spec.model or rec.model,
            name=spec.name,
            origin="web",
        )
        new = self._successor(rec, start)
        entry = {"ref": data.ref_of(rec), "sid": ids.sid(rec.host, rec.key), "at": self.stamp()}
        self.change(new.key, event="duplicate", duplicate_of=entry)
        return self.card(self.world.records[new.key])

    @api
    def revive(self, ref: str, expect_since: str | None, actor: Actor) -> Card:
        rec = self._source(ref, "revive", expect_since, actor)
        if not rec.session_id or "resume" not in data.KIND_CAPS[rec.kind]:
            raise Refused("unsupported", "this agent has no session that can be resumed")
        self.new_run(rec.key)
        self.change(rec.key, "idle", event="revive")
        return self.card(self.world.records[rec.key])

    # -- deleting

    def _deletable(self, ref: str, actor: Actor, expect: str | None) -> Agent:
        rec = self.find(ref)
        self.need_host(rec.host)
        rails.check(actor, "delete", rec, expect)
        return rec

    def _remove(self, rec: Agent) -> None:
        """Take a record out, with its subagents and every place that names them."""
        family = [rec, *(r for r in self.world.records.values() if r.parent == rec.key)]
        refs = [data.ref_of(r) for r in family]

        def change() -> None:
            self.take_out(refs)
            self.world.assign = {k: v for k, v in self.world.assign.items() if k not in refs}

        self.apply_whole("set", change)
        for gone in family:
            ref = data.ref_of(gone)
            self.new_run(gone.key)
            del self.world.records[gone.key]
            del self.rows[gone.key]
            self.world.outbox.pop(ref, None)
            if gone.session_id and not gone.parent:  # the conversation itself is kept
                past = Session(
                    gone.kind,
                    gone.host,
                    gone.session_id,
                    gone.cwd,
                    redact.text(gone.task),
                    gone.last_event_at,
                )
                self.world.past.append(past)
            self.bump()
            self.emit("agent.removed", {"key": gone.key}, gone)

    @api
    def delete(self, ref: str, expect_since: str | None, actor: Actor) -> str:
        owner_only(actor)
        rec = self._deletable(ref, actor, expect_since)
        self._remove(rec)
        return data.ref_of(rec)

    @api
    def delete_dead(
        self, refs: Sequence[str], actor: Actor, *, dry_run: bool = False
    ) -> tuple[DeleteResult, ...]:
        owner_only(actor)
        results = []
        for ref in dict.fromkeys(refs):
            try:
                rec = self._deletable(ref, actor, None)
            except (NotFound, Refused) as error:
                results.append(DeleteResult(ref, False, code=error.code, why=str(error)))
                continue
            results.append(DeleteResult(data.ref_of(rec), True, deleted=not dry_run))
            if not dry_run:
                self._remove(rec)
        return tuple(results)
