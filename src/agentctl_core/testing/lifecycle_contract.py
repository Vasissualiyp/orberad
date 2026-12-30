"""The backend contract for dismissing, handoff, duplicate, delete, revive and past work.

Mixed into BackendContract; a method named in `planned` is skipped."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import (
    Actor,
    Card,
    DuplicateSpec,
    HandoffPreview,
    HandoffSpec,
    PaneText,
    SearchResult,
    SessionList,
)

PERSON = Actor("web", human=True, via="click")
VIEWER = Actor("web", human=True, via="click", role="viewer")


def _same(value: Any, cls: type) -> None:
    assert from_dict(cls, to_dict(value)) == value


def _code(call: Any) -> str:
    with pytest.raises(Refused) as caught:
        call()
    return caught.value.code


class LifecycleContract:
    resumes: ClassVar[str] = "claude"  # a kind with the cap "resume" that can be started

    def subagent(self, backend: Any) -> Card:
        """A subagent; a backend whose fleet starts without one makes it here."""
        return next(c for c in backend.fleet(all=True).cards if c.sub)

    def answered(self, backend: Any) -> None:
        """Wait until every machine has answered since the last change."""

    def dead(self, backend: Any, kind: str | None = None) -> Card:
        card = self.started(backend, kind=kind)
        backend.act(card.ref, "kill", {"confirm_sid": card.sid}, PERSON)
        self.settle(backend)
        return backend.agent(card.ref).card

    def test_dismiss_hides_until_it_is_taken_back(self, backend: Any) -> None:
        ref = self.started(backend).ref
        assert backend.act(ref, "dismiss", {}, PERSON)["card"].dismissed
        fleet = backend.fleet()
        assert fleet.dismissed_count >= 1
        assert next(c for c in fleet.cards if c.ref == ref).dismissed
        assert not backend.act(ref, "undismiss", {}, PERSON)["card"].dismissed
        assert _code(lambda: backend.act(ref, "dismiss", {"expect_since": "x"}, PERSON)) == "stale"
        assert _code(lambda: backend.act(ref, "dismiss", {}, VIEWER)) == "viewer"

    def test_handoff(self, backend: Any) -> None:
        self.has("handoff_preview", "handoff")
        old = self.started(backend)
        before, rev = [c.ref for c in backend.fleet().cards], backend.fleet().rev
        preview = backend.handoff_preview(old.ref, HandoffSpec(), PERSON)
        _same(preview, HandoffPreview)
        assert preview.source == old.ref and preview.defaults["kind"] in preview.kinds
        assert preview.brief and preview.transcript.turns > 0
        without = backend.handoff_preview(old.ref, HandoffSpec(transcript=False), PERSON)
        assert without.transcript.turns == without.transcript.bytes == 0
        assert [c.ref for c in backend.fleet().cards] == before
        assert backend.fleet().rev == rev, "a preview changes nothing"
        spec = HandoffSpec(kind=self.kind, note="check the tests", close_source=True)
        done = backend.handoff(old.ref, spec, PERSON)
        self.settle(backend)
        card, source = done["card"], done["from"]
        assert card.ref not in before and source.ref == old.ref
        assert card.handoff_from["ref"] == old.ref and source.handoff_to[-1]["ref"] == card.ref
        assert backend.agent(old.ref).card.word == "dead"

    def test_duplicate(self, backend: Any) -> None:
        self.has("duplicate")
        old = self.started(backend)
        card = backend.duplicate(old.ref, DuplicateSpec(prompt="again"), PERSON)
        _same(card, Card)
        assert card.ref != old.ref and (card.kind, card.cwd) == (old.kind, old.cwd)
        assert card.handoff_from is None

    def test_delete_is_for_dead_records(self, backend: Any) -> None:
        self.has("delete", "delete_dead")
        live = self.started(backend)
        assert _code(lambda: backend.delete(live.ref, None, PERSON)) == "alive"
        first, second = self.dead(backend), self.dead(backend)
        assert _code(lambda: backend.delete(first.ref, "x", PERSON)) == "stale"
        refs = (live.ref, second.ref, "box1/fake-ffffffffffff")
        self.answered(backend)
        rev = backend.fleet().rev
        tried = backend.delete_dead(refs, PERSON, dry_run=True)
        assert [r.eligible for r in tried] == [False, True, False]
        assert [r.code for r in tried] == ["alive", "", "not_found"]
        assert not any(r.deleted for r in tried) and backend.agent(second.ref)
        assert backend.fleet().rev == rev, "a dry run changes nothing"
        assert [r.deleted for r in backend.delete_dead(refs, PERSON)] == [False, True, False]
        assert backend.delete(first.ref, first.state_since, PERSON) == first.ref
        left = [c.ref for c in backend.fleet().cards]
        assert live.ref in left and first.ref not in left and second.ref not in left
        with pytest.raises(NotFound):
            backend.agent(first.ref)

    def test_a_subagent_is_left_to_its_owner(self, backend: Any) -> None:
        sub = self.subagent(backend)
        confirm = {"confirm_sid": sub.sid}
        assert _code(lambda: backend.act(sub.ref, "kill", confirm, PERSON)) == "subagent"
        self.has("delete", "delete_dead", "revive", "handoff", "duplicate")
        assert _code(lambda: backend.delete(sub.ref, None, PERSON)) == "subagent"
        assert [r.code for r in backend.delete_dead((sub.ref,), PERSON)] == ["subagent"]
        assert _code(lambda: backend.revive(sub.ref, None, PERSON)) == "subagent"
        assert _code(lambda: backend.handoff(sub.ref, HandoffSpec(), PERSON)) == "subagent"
        assert _code(lambda: backend.duplicate(sub.ref, DuplicateSpec(), PERSON)) == "subagent"

    def test_revive_needs_a_harness_that_resumes(self, backend: Any) -> None:
        self.has("revive")
        caps = {k.id: k.caps for k in backend.start_options().kinds}
        if "resume" in caps[self.kind]:
            pytest.skip(f"{self.kind} resumes")
        card = self.dead(backend)
        assert _code(lambda: backend.revive(card.ref, None, PERSON)) == "unsupported"

    def test_revive(self, backend: Any) -> None:
        self.has("revive")
        card = self.dead(backend, self.resumes)
        assert card.resumable
        back = backend.revive(card.ref, card.state_since, PERSON)
        assert back.ref == card.ref and back.word != "dead" and not back.resumable
        assert _code(lambda: backend.revive(card.ref, None, PERSON)) == "alive"

    def test_search_and_sessions(self, backend: Any) -> None:
        self.has("search", "sessions")
        ref = self.started(backend, prompt="look for the xylophone").ref
        found = backend.search("xylophone", scope=ref)
        _same(found, SearchResult)
        assert found.hits and all(h.ref == ref for h in found.hits)
        hit = found.hits[0]
        assert "xylophone" in hit.words
        self.opens_at(backend, ref, hit.turn)
        assert backend.search("nowhere-at-all").hits == ()
        secret = "ghp_" + "Ab3" * 12
        self.started(backend, prompt=f"the quokka uses {secret} here")
        shown = backend.search("quokka").hits
        assert shown and not any(secret in h.snippet for h in shown)
        assert backend.search(secret[:12]).hits == (), "hidden text must not be found either"
        assert _code(lambda: backend.search("a")) == "bad_request"
        sessions = backend.sessions(kind=self.kind)
        _same(sessions, SessionList)
        assert ref in [s.ref for s in sessions.sessions]

    def opens_at(self, backend: Any, ref: str, turn: str) -> None:
        """A hit opens at its turn; a harness without the cap "around" may refuse instead."""
        try:
            page = backend.transcript(ref, around=turn)
        except Refused as refused:
            caps = {k.id: k.caps for k in backend.start_options().kinds}
            assert refused.code == "unsupported" and "around" not in caps[self.kind]
        else:
            assert turn in [t.id for t in page.turns]

    def test_fit_the_screen(self, backend: Any) -> None:
        self.has("screen_fit")
        pane = backend.screen(self.started(backend).ref, fit=(90, 30))
        _same(pane, PaneText)
        assert pane.fit and (pane.cols, pane.rows) == (90, 30)
