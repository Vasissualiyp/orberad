"""Tests every Backend must pass.

Subclass it in a test module, with a name pytest collects, and define `make_backend`:

    class TestMyBackend(BackendContract):
        def make_backend(self):
            return MyBackend()

`planned` names the Backend methods this one does not have yet ("act.answer" and "act.continue"
name single actions); those must raise NotImplementedError("planned: ..."). A backend that needs
pytest fixtures takes them in an autouse fixture of the subclass.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from typing import Any, ClassVar

import pytest

from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import (
    Actor,
    Card,
    DuplicateSpec,
    Fleet,
    HandoffSpec,
    HostRow,
    Page,
    PaneText,
    Registry,
    StartSpec,
    TurnPage,
    Workspace,
)
from agentctl_core.testing.group_contract import GroupContract
from agentctl_core.testing.lifecycle_contract import LifecycleContract
from agentctl_core.web.backend import (
    AgentView,
    DirListing,
    ModelInfo,
    OutboxFile,
    StartOptions,
    ToolText,
    Upload,
)

PERSON = Actor("web", human=True, device="d-test", via="click")
MISSING = "nobody-000000000000"

# method -> a call with harmless arguments, for the methods that may be planned
CALLS: dict[str, Callable[[Any, str], Any]] = {
    "fleet": lambda b, ref: b.fleet(),
    "agent": lambda b, ref: b.agent(ref),
    "transcript": lambda b, ref: b.transcript(ref),
    "tool_output": lambda b, ref: b.tool_output(ref, "none"),
    "screen": lambda b, ref: b.screen(ref),
    "start": lambda b, ref: b.start(StartSpec("fake", "~", PERSON)),
    "act": lambda b, ref: b.act(ref, "pin", {"pinned": True}, PERSON),
    "act.answer": lambda b, ref: b.act(ref, "answer", {"expect_since": "x", "choice": "1"}, PERSON),
    "act.continue": lambda b, ref: b.act(ref, "continue", {}, PERSON),
    "start_options": lambda b, ref: b.start_options(),
    "complete_dir": lambda b, ref: b.complete_dir(host=None, path="~/"),
    "models": lambda b, ref: b.models(kind="fake"),
    "hosts": lambda b, ref: b.hosts(),
    "groups": lambda b, ref: b.groups(),
    "group_op": lambda b, ref: b.group_op("new", {"name": "contract"}, PERSON, None),
    "upload": lambda b, ref: b.upload(ref, "a.txt", iter([b"abc"]), 3, None, PERSON),
    "outbox": lambda b, ref: b.outbox(ref),
    "outbox_open": lambda b, ref: b.outbox_open(ref, "none"),
    "timeline": lambda b, ref: b.timeline(None, "", "", None, 10),
    "timeline_lanes": lambda b, ref: b.timeline_lanes(None, "", "", None),
    "workspaces": lambda b, ref: b.workspaces(),
    "workspace_delete": lambda b, ref: b.workspace_delete("w-contract", None, PERSON),
    "workspace_order": lambda b, ref: b.workspace_order(["w-contract"], PERSON),
    "workspace_save": lambda b, ref: b.workspace_save(
        "w-contract", "Contract", {"type": "panel", "panel": "list"}, None, PERSON
    ),
    "settings": lambda b, ref: b.settings(),
    "settings_save": lambda b, ref: b.settings_save("core", {}, None, PERSON),
    "act.model": lambda b, ref: b.act(ref, "model", {"model": "fake-1"}, PERSON),
    "screen_fit": lambda b, ref: b.screen(ref, fit=(80, 24)),
    "handoff_preview": lambda b, ref: b.handoff_preview(ref, HandoffSpec(), PERSON),
    "handoff": lambda b, ref: b.handoff(ref, HandoffSpec(), PERSON),
    "duplicate": lambda b, ref: b.duplicate(ref, DuplicateSpec(), PERSON),
    "delete": lambda b, ref: b.delete(ref, None, PERSON),
    "delete_dead": lambda b, ref: b.delete_dead((ref,), PERSON),
    "revive": lambda b, ref: b.revive(ref, None, PERSON),
    "search": lambda b, ref: b.search("word"),
    "sessions": lambda b, ref: b.sessions(),
}


def round_trip(value: Any, cls: type) -> None:
    assert isinstance(value, cls)
    assert from_dict(cls, to_dict(value)) == value


def wait_for(check: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


class BackendContract(GroupContract, LifecycleContract):
    planned: ClassVar[set[str]] = set()
    kind: ClassVar[str] = "fake"
    #: (owner, name, a value other than the one in force) of a number the backend lets change
    settings_sample: ClassVar[tuple[str, str, int]]

    def make_backend(self) -> Any:
        raise NotImplementedError("the subclass makes the backend")

    def start_cwd(self) -> str:
        """An existing directory for started agents."""
        return "~"

    def settle(self, backend: Any) -> None:
        """Let the backend finish what a start or a send set going."""

    def pump(self, backend: Any) -> None:
        """Deliver events that wait for something to carry them (a journal tailer)."""

    @pytest.fixture
    def backend(self) -> Any:
        return self.make_backend()

    def started(self, backend: Any, prompt: str | None = "hello", kind: str | None = None) -> Card:
        spec = StartSpec(kind or self.kind, self.start_cwd(), PERSON, prompt=prompt)
        card = backend.start(spec)
        self.settle(backend)
        return card

    def has(self, *names: str) -> None:
        missing = [n for n in names if n in self.planned]
        if missing:
            pytest.skip(f"planned: {', '.join(missing)}")

    # -- planned methods

    def test_planned_methods_say_so(self, backend: Any) -> None:
        assert self.planned <= set(CALLS)
        ref = self.started(backend).ref if self.planned else ""
        for name in sorted(self.planned):
            with pytest.raises(NotImplementedError, match=r"^planned: "):
                CALLS[name](backend, ref)

    # -- fleet and agents

    def test_fleet_is_ranked_and_its_rev_moves_on_a_change(self, backend: Any) -> None:
        card = self.started(backend)
        before = backend.fleet()
        round_trip(before, Fleet)
        assert card.ref in [c.ref for c in before.cards]
        pinned = [c.pinned for c in before.cards]
        assert pinned == sorted(pinned, reverse=True)
        assert before.epoch == backend.epoch
        backend.act(card.ref, "label", {"label": "changed"}, PERSON)
        after = backend.fleet()
        assert after.rev > before.rev
        assert next(c for c in after.cards if c.ref == card.ref).title == "changed"

    def test_start_gives_a_card_of_the_fleet(self, backend: Any) -> None:
        card = backend.start(
            StartSpec(self.kind, self.start_cwd(), PERSON, prompt="count to three")
        )
        round_trip(card, Card)
        assert card.state in ("working", "idle")
        assert card.ref in [c.ref for c in backend.fleet().cards]

    def test_agent_view(self, backend: Any) -> None:
        card = self.started(backend)
        view = backend.agent(card.ref)
        assert view.card.ref == card.ref
        assert view.record["key"] == card.key
        assert from_dict(AgentView, to_dict(view)) == view

    @pytest.mark.parametrize(
        "name",
        [
            *("agent", "transcript", "screen", "act", "tool_output", "upload", "outbox"),
            *("outbox_open", "handoff_preview", "handoff", "duplicate", "delete", "revive"),
        ],
    )
    def test_unknown_agent_is_not_found(self, backend: Any, name: str) -> None:
        self.has(name)
        with pytest.raises(NotFound):
            CALLS[name](backend, MISSING)

    def test_screen(self, backend: Any) -> None:
        self.has("screen")
        round_trip(backend.screen(self.started(backend).ref), PaneText)

    def test_hosts_and_start_options(self, backend: Any) -> None:
        self.has("hosts", "start_options")
        hosts = backend.hosts()
        assert any(h.local for h in hosts)
        for row in hosts:
            round_trip(row, HostRow)
        options = backend.start_options()
        round_trip(options, StartOptions)
        assert self.kind in [k.id for k in options.kinds]
        assert options.defaults["kind"] in [k.id for k in options.kinds]

    def test_now_does_not_go_back(self, backend: Any) -> None:
        first = backend.now()
        assert backend.now() >= first

    # -- transcripts

    def test_transcript_cursors(self, backend: Any) -> None:
        self.has("transcript")
        ref = self.started(backend).ref
        page = backend.transcript(ref)
        round_trip(page, TurnPage)
        assert len({t.id for t in page.turns}) == len(page.turns)
        unchanged = backend.transcript(ref, since=page.cursor)
        assert unchanged.turns == () and not unchanged.reset
        backend.act(ref, "send", {"text": "and again"}, PERSON)
        self.settle(backend)
        newer = backend.transcript(ref, since=page.cursor)
        assert not newer.reset
        assert not set(map(repr, newer.turns)) & set(map(repr, page.turns))
        assert backend.transcript(ref, since=newer.cursor).turns == ()

    def test_a_cursor_that_does_not_fit_resets(self, backend: Any) -> None:
        self.has("transcript")
        ref = self.started(backend).ref
        page = backend.transcript(ref, since="nonsense")
        assert page.reset
        assert page.turns == backend.transcript(ref).turns

    def test_paging_backwards(self, backend: Any) -> None:
        self.has("transcript")
        ref = self.started(backend).ref
        for text in ("one", "two", "three"):
            backend.act(ref, "send", {"text": text}, PERSON)
            self.settle(backend)
        newest = backend.transcript(ref, limit=1)
        if not newest.truncated_before:
            pytest.skip("the conversation has a single turn")
        older = backend.transcript(ref, before=newest.first, limit=1)
        assert len(older.turns) == 1
        assert older.turns[0].id != newest.turns[0].id

    # -- actions

    def test_stale_refusal_carries_the_state(self, backend: Any) -> None:
        card = self.started(backend)
        with pytest.raises(Refused) as caught:
            args = {"text": "x", "expect_since": "1999-01-01T00:00:00+00:00"}
            backend.act(card.ref, "send", args, PERSON)
        assert caught.value.code == "stale"
        now = backend.agent(card.ref).card
        assert caught.value.extra == {"state": now.state, "state_since": now.state_since}

    def test_kill_and_dead_refusal(self, backend: Any) -> None:
        card = self.started(backend)
        current = backend.agent(card.ref).card
        args = {"expect_since": current.state_since, "confirm_sid": current.sid}
        result = backend.act(card.ref, "kill", args, PERSON)
        assert result["killed"] is True
        assert result["card"].state == "dead"
        with pytest.raises(Refused) as caught:
            backend.act(card.ref, "send", {"text": "x"}, PERSON)
        assert caught.value.code == "dead"

    def test_a_kill_that_names_another_agent_is_refused(self, backend: Any) -> None:
        card = self.started(backend)  # finished, so no name was needed
        with pytest.raises(Refused) as caught:
            backend.act(card.ref, "kill", {"confirm_sid": "wrong"}, PERSON)
        assert caught.value.code == "confirm_required"
        assert backend.agent(card.ref).card.word != "dead"

    def test_unknown_action(self, backend: Any) -> None:
        ref = self.started(backend).ref
        with pytest.raises(Refused) as caught:
            backend.act(ref, "dance", {}, PERSON)
        assert caught.value.code == "bad_request"

    def test_a_viewer_only_looks(self, backend: Any) -> None:
        ref = self.started(backend).ref
        viewer = Actor("web", human=True, via="click", role="viewer")
        with pytest.raises(Refused) as caught:
            backend.act(ref, "send", {"text": "x"}, viewer)
        assert caught.value.code == "viewer"

    def test_send_and_small_actions(self, backend: Any) -> None:
        ref = self.started(backend).ref
        assert backend.act(ref, "send", {"text": "go on"}, PERSON)["sent"] is True
        assert backend.act(ref, "pin", {"pinned": True}, PERSON)["card"].pinned
        assert backend.act(ref, "mark", {"state": "done"}, PERSON)["card"].word == "done"
        assert "seen" in backend.act(ref, "seen", {}, PERSON)

    def test_subscribe(self, backend: Any) -> None:
        ref = self.started(backend).ref
        self.pump(backend)
        seen: list = []
        unsubscribe = backend.subscribe(seen.append)
        backend.act(ref, "send", {"text": "hi"}, PERSON)
        self.pump(backend)
        wait_for(lambda: any(e.name.startswith("agent.") and e.scope == ref for e in seen))
        unsubscribe()
        self.pump(backend)
        count = len(seen)
        backend.act(ref, "pin", {"pinned": True}, PERSON)
        self.pump(backend)
        assert len(seen) == count
        unsubscribe()  # twice is harmless

    # -- the rest, when the backend has it

    def test_optional_reads_have_the_declared_shapes(self, backend: Any) -> None:
        ref = self.started(backend).ref
        shapes: dict[str, tuple[type, bool]] = {
            "complete_dir": (DirListing, False),
            "models": (ModelInfo, True),
            "groups": (Registry, False),
            "outbox": (OutboxFile, True),
            "timeline": (Page, False),
            "workspaces": (Workspace, True),
        }
        for name, (cls, many) in shapes.items():
            if name in self.planned:
                continue
            result = CALLS[name](backend, ref)
            for item in result if many else (result,):
                round_trip(item, cls)
        if "settings" not in self.planned:
            assert set(backend.settings()) == {"rev", "values"}

    def test_timeline_pages_and_lanes(self, backend: Any) -> None:
        self.has("timeline", "timeline_lanes")
        self.started(backend)
        round_trip(backend.timeline(None, "", "", None, 10, cursor=""), Page)
        lanes = backend.timeline_lanes(None, "", "", None)
        assert {"start", "end", "res", "truncated", "stale", "lanes"} <= set(lanes)

    def test_workspaces_are_ordered_and_deleted(self, backend: Any) -> None:
        self.has("workspace_save", "workspace_delete", "workspace_order")
        root = {"type": "panel", "id": "p-contract", "panel": "list", "state": {}}
        for ident in ("w-one", "w-two"):
            backend.workspace_save(ident, ident, root, None, PERSON)
        found = backend.workspace_order(["w-two", "nothing", "w-one"], PERSON)
        assert [w.id for w in found][:2] == ["w-two", "w-one"]
        assert [w.id for w in backend.workspaces()][:2] == ["w-two", "w-one"]
        with pytest.raises((Conflict, Refused)):
            backend.workspace_delete("w-one", 99, PERSON)
        viewer = Actor("web", human=True, via="click", role="viewer")
        with pytest.raises(Refused):
            backend.workspace_delete("w-one", None, viewer)
        backend.workspace_delete("w-one", 1, PERSON)
        assert "w-one" not in [w.id for w in backend.workspaces()]
        with pytest.raises(NotFound):
            backend.workspace_delete("w-one", None, PERSON)

    def test_a_saved_setting_is_read_back(self, backend: Any) -> None:
        self.has("settings", "settings_save")
        owner, name, value = self.settings_sample
        rev = backend.settings()["rev"]
        saved = backend.settings_save(owner, {name: value}, rev, PERSON)
        assert saved["rev"] > rev and saved["values"][owner][name] == value
        assert backend.settings() == saved
        with pytest.raises(Conflict) as caught:
            backend.settings_save(owner, {name: value}, rev, PERSON)
        assert caught.value.current == saved["rev"]

    def test_settings_that_are_refused(self, backend: Any) -> None:
        self.has("settings_save")
        owner, name, value = self.settings_sample
        before = backend.settings()
        with pytest.raises(NotFound):
            backend.settings_save("nobody", {}, None, PERSON)
        for values in ({"no.such": 1}, {name: "many"}, {name: True}, {name: -1}):
            with pytest.raises(Refused) as caught:
                backend.settings_save(owner, values, None, PERSON)
            assert caught.value.code == "bad_request", values
        viewer = Actor("web", human=True, via="click", role="viewer")
        with pytest.raises(Refused) as caught:
            backend.settings_save(owner, {name: value}, None, viewer)
        assert caught.value.code == "viewer"
        assert backend.settings() == before

    def test_upload(self, backend: Any) -> None:
        self.has("upload")
        ref = self.started(backend).ref
        upload = backend.upload(ref, "../a b.txt", iter([b"ab", b"c"]), 3, None, PERSON)
        round_trip(upload, Upload)
        assert upload.bytes == 3 and "/" not in upload.name and upload.rel.endswith(upload.name)

    def test_tool_output_shape(self, backend: Any) -> None:
        self.has("tool_output")
        ref = self.started(backend).ref
        with contextlib.suppress(NotFound, Refused):
            round_trip(backend.tool_output(ref, "none"), ToolText)
