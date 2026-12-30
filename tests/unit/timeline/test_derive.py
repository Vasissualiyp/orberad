from __future__ import annotations

import pytest

from agentctl_core.kernel.contrib import TimelineKind
from agentctl_core.kernel.types import Event
from agentctl_core.model.types import TimelineEvent
from agentctl_core.timeline.derive import BUILTIN, DeriveCtx, derive, retention_of, summary

PING = TimelineKind(
    "x.sample.ping",
    {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "f": {"type": "number"},
            "s": {"type": "string"},
            "b": {"type": "boolean"},
            "wrong": {"type": "integer"},
            "flag": {"type": "integer"},
            "list": {"type": "array"},
        },
    },
    retention="short",
)
CTX = DeriveCtx("box1", {PING.type: PING})


def run(name: str, data: dict, scope: str | None = "box1/fake-a1") -> TimelineEvent | None:
    event = Event(name, data, scope=scope, ts="2026-01-02T10:00:00+00:00", id="2026-01-02:99")
    return derive(event, CTX)


@pytest.mark.parametrize(
    ("name", "kind", "data", "kept", "retention"),
    [
        ("agent.added", "agent.started", {"key": "k", "rev": 1}, {}, "long"),
        (
            "agent.changed",
            "agent.state",
            {"from": "working", "to": "idle", "event": "Stop", "rev": 2},
            {"from": "working", "to": "idle", "event": "Stop"},
            "normal",
        ),
        ("agent.removed", "agent.removed", {"key": "k"}, {}, "long"),
        (
            "agent.sent",
            "agent.sent",
            {"text": "  first\nsecond", "surface": "web", "device": "d"},
            {"text": "first", "surface": "web"},
            "normal",
        ),
        (
            "agent.sent",
            "agent.sent",
            {"text": "hi", "surface": "mcp", "from": "box2/fake-a", "hop": 2},
            {"text": "hi", "surface": "mcp", "from": "box2/fake-a", "hop": 2},
            "normal",
        ),
        (
            "agent.answered",
            "agent.answered",
            {"what": "permission", "choice": "1", "surface": "cli", "labels": ["Yes"]},
            {"what": "permission", "choice": "1", "surface": "cli"},
            "normal",
        ),
        ("agent.renamed", "agent.renamed", {"name": "otter"}, {"name": "otter"}, "long"),
        ("agent.model_switched", "agent.model", {"model": "m"}, {"model": "m"}, "normal"),
        ("agent.handoff", "agent.handoff", {"to": "box1/x", "kind": "fake"}, None, "long"),
        ("agent.duplicated", "agent.duplicated", {"to": "box1/x", "kind": "fake"}, None, "long"),
        ("agent.revived", "agent.revived", {}, {}, "long"),
        ("agent.continued", "agent.continued", {}, {}, "long"),
        ("agent.deleted", "agent.deleted", {}, {}, "long"),
        ("agent.uploaded", "agent.uploaded", {"name": "a.txt", "bytes": 3}, None, "normal"),
        ("agent.published", "agent.published", {"name": "a.txt", "bytes": 3}, None, "normal"),
        ("group.changed", "group.changed", {"op": "new", "group": "g-a", "rev": 1},
         {"op": "new", "group": "g-a"}, "long"),
        ("host.up", "host.up", {"host": "box2", "status": "ok"}, {"status": "ok"}, "short"),
        ("host.down", "host.down", {"host": "box2", "status": "x"}, {"status": "x"}, "short"),
    ],
)  # fmt: skip
def test_the_table(name: str, kind: str, data: dict, kept: dict | None, retention: str) -> None:
    found = run(name, data)
    assert (
        found is not None and found.kind == kind and found.data == (data if kept is None else kept)
    )
    assert found.id == "box1:2026-01-02:99" and found.group is None and found.ref == "box1/fake-a1"
    assert retention_of(kind, CTX) == retention == BUILTIN[kind]
    assert found.host == (data.get("host") or "box1")


def test_hosts_and_refs() -> None:
    other = run("agent.added", {}, scope="box2/fake-b")
    assert other and other.host == "box2" and other.id.startswith("box1:")
    for scope in (None, "g-app", "a/b/c", "box1/.."):
        found = run("group.changed", {"op": "new"}, scope=scope)
        assert found and found.ref is None and found.host == "box1"


@pytest.mark.parametrize(
    "data", [{}, {"from": "idle"}, {"to": "idle"}, {"from": "idle", "to": "idle"}]
)
def test_a_change_without_a_new_state_is_nothing(data: dict) -> None:
    assert run("agent.changed", {**data, "event": "e"}) is None


def test_other_events_are_nothing() -> None:
    for name in ("agent.pretrusted", "agent.state", "x.other.ping", "workspace.changed"):
        assert run(name, {"n": 1}) is None


def test_plugin_fields_by_type() -> None:
    data = {"n": 1, "f": 1.5, "s": "y" * 300, "b": False, "wrong": "1", "flag": True,
            "list": [1], "undeclared": 2}  # fmt: skip
    found = run(PING.type, data)
    assert found and found.data == {"n": 1, "f": 1.5, "s": "y" * 120, "b": False}
    assert retention_of(PING.type, CTX) == "short"


def test_strings_are_cut() -> None:
    found = run("agent.renamed", {"name": "n" * 500})
    assert found and found.data["name"] == "n" * 120


@pytest.mark.parametrize(
    ("kind", "data", "line"),
    [
        ("agent.state", {"from": "working", "to": "waiting_input", "event": "Stop"},
         "working -> waiting_input (Stop)"),
        ("agent.sent", {"text": "hello", "surface": "web"}, "sent: hello"),
        ("agent.answered", {"what": "permission"}, "answered permission"),
        ("x.sample.ping", {"n": 2, "b": True}, "x.sample.ping b=True n=2"),
        ("agent.started", {}, "agent.started"),
    ],
)  # fmt: skip
def test_summary(kind: str, data: dict, line: str) -> None:
    assert summary(TimelineEvent("", kind, data=data)) == line


def test_summary_is_one_capped_line() -> None:
    line = summary(TimelineEvent("", "x.a.b", data={"s": "a\nb" * 200}))
    assert len(line) == 160 and "\n" not in line
