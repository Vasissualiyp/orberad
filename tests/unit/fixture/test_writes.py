"""Uploads, outbox, groups, workspaces, settings, timeline, choices and the fault switch."""

from __future__ import annotations

import pytest

from agentctl_core.kernel.contrib import SettingsSchema
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model.types import Actor
from agentctl_core.web.fixture import FixtureBackend
from agentctl_core.web.fixture.actions import MAX_UPLOAD
from agentctl_core.web.fixture.data import KEYS

PERSON = Actor("web", human=True, via="click")
VIEWER = Actor("web", role="viewer")


@pytest.fixture
def b() -> FixtureBackend:
    return FixtureBackend()


def test_upload_counts_and_limits(b: FixtureBackend) -> None:
    ref = KEYS["marked"]
    one = b.upload(ref, "shot.png", iter([b"1234"]), 4, None, PERSON)
    two = b.upload(ref, "b.bin", iter([b"1"]), 1, one.dir, PERSON)
    assert one.mime == "image/png" and one.bytes == 4 and two.dir == one.dir
    assert one.path == f"/home/alice/src/docs/{one.rel}"
    for chunks, length in (([b"12"], 3), ([b"x" * (MAX_UPLOAD + 1)], 1)):
        with pytest.raises(Refused):
            b.upload(ref, "a", iter(chunks), length, None, PERSON)
    with pytest.raises(Refused):
        b.upload(ref, "a", iter([]), MAX_UPLOAD + 1, None, PERSON)
    with pytest.raises(Refused):
        b.upload(ref, "a", iter([b"1"]), 1, "../x", PERSON)
    with pytest.raises(Refused):
        b.upload(ref, "a", iter([b"1"]), 1, None, VIEWER)


def test_outbox(b: FixtureBackend) -> None:
    files = b.outbox(KEYS["unseen"])
    assert [f.name for f in files] == ["report.md", "results.csv"]
    chunks, size = b.outbox_open(KEYS["unseen"], "report.md")
    body = b"".join(chunks)
    assert len(body) == size == files[0].size and body.startswith(b"# Report")
    assert b.outbox(KEYS["marked"]) == ()
    for name in ("none", "../report.md"):
        with pytest.raises(NotFound):
            b.outbox_open(KEYS["unseen"], name)


def test_group_operations_and_revisions(b: FixtureBackend) -> None:
    rev = b.groups().rev
    made = b.group_op("new", {"name": "Side Work"}, PERSON, rev)
    assert made.rev == rev + 1 and "g-side-work" in [g.id for g in made.groups]
    with pytest.raises(Conflict) as caught:
        b.group_op("new", {"name": "x"}, PERSON, rev)
    assert caught.value.current == made.rev
    renamed = b.group_op(
        "rename", {"group": "g-side-work", "new_name": "S", "colour": 5}, PERSON, None
    )
    assert next(g for g in renamed.groups if g.id == "g-side-work").colour == 5
    ref = b.agent(KEYS["plugin"]).card.ref
    moved = b.group_op("set", {"ids": [ref], "group": "g-side-work"}, PERSON, None)
    assert moved.assign[ref].group == "g-side-work"
    assert b.agent(ref).card.group_id == "g-side-work"
    b.group_op("set", {"ids": [ref], "auto": True}, PERSON, None)
    assert b.agent(ref).card.group_id is None
    ordered = b.group_op("order", {"group": "g-side-work", "n": 0}, PERSON, None)
    assert ordered.groups[0].id == "g-side-work"
    gone = b.group_op("rm", {"group": "g-docs", "yes": True}, PERSON, None)
    assert "g-docs" not in [g.id for g in gone.groups] and not gone.assign.get("box1/fake-fx12")
    again = b.group_op("new", {"name": "docs"}, PERSON, None)
    assert "g-docs-2" in [g.id for g in again.groups]  # ids are never reused


def test_layout_has_its_own_revision(b: FixtureBackend) -> None:
    before = b.groups()
    patch = {
        "layouts": {"g-docs": {"x": 1, "y": 2}, "g-demo-project": None, "__none": {"x": 0, "y": 0}}
    }
    after = b.group_op("layout", patch, PERSON, before.layout_rev)
    assert after.layout_rev == before.layout_rev + 1 and after.rev == before.rev
    assert set(after.layout) == {"g-docs", "__none"} and after.layout["g-docs"].y == 2.0
    with pytest.raises(Conflict):
        b.group_op("layout", patch, PERSON, before.layout_rev)
    assert b.group_op("layout", {"reset": True}, PERSON, None).layout == {}


@pytest.mark.parametrize(
    ("op", "args", "error"),
    [
        ("fly", {}, Refused),
        ("merge", {}, Refused),
        ("new", {"name": ""}, Refused),
        ("new", {"name": "a", "colour": 999}, Refused),
        ("rm", {"group": "g-none"}, NotFound),
        ("set", {"ids": [], "auto": True}, Refused),
        ("set", {"ids": ["nobody"], "group": "g-docs"}, NotFound),
        ("layout", {"layouts": {"g-docs": {"x": "a", "y": 1}}}, Refused),
    ],
)
def test_group_refusals_change_nothing(
    b: FixtureBackend, op: str, args: dict, error: type[Exception]
) -> None:
    before = b.groups()
    with pytest.raises(error):
        b.group_op(op, args, PERSON, None)
    assert b.groups() == before
    with pytest.raises(Refused):
        b.group_op("new", {"name": "x"}, VIEWER, None)


def test_workspaces(b: FixtureBackend) -> None:
    assert [w.id for w in b.workspaces()] == ["w-main", "w-review", "w-plugin"]
    root = {"type": "panel", "id": "p", "panel": "list", "state": {}}
    saved = b.workspace_save("w-new", "New", root, 0, PERSON)
    assert saved.rev == 1
    assert b.workspace_save("w-new", "Newer", root, 1, PERSON).rev == 2
    with pytest.raises(Conflict):
        b.workspace_save("w-new", "Old", root, 1, PERSON)
    with pytest.raises(Conflict):
        b.workspace_save("w-other", "Old", root, 3, PERSON)
    for ident, name, tree in (("a/b", "n", root), ("w", "", root), ("w", "n", {"type": "x"})):
        with pytest.raises(Refused):
            b.workspace_save(ident, name, tree, None, PERSON)


def test_settings_are_checked_against_the_schema(b: FixtureBackend) -> None:
    now = b.settings()
    assert set(now["values"]) == {"core", "fixture"}
    saved = b.settings_save("fixture", {"limit": 7, "mode": "loud"}, now["rev"], PERSON)
    assert saved["rev"] == now["rev"] + 1 and saved["values"]["fixture"]["limit"] == 7
    with pytest.raises(Conflict):
        b.settings_save("fixture", {"limit": 8}, now["rev"], PERSON)
    for bad in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"mode": "no"}, {"zzz": 1}):
        with pytest.raises(Refused):
            b.settings_save("fixture", bad, None, PERSON)
    with pytest.raises(NotFound):
        b.settings_save("nobody", {}, None, PERSON)
    assert b.settings()["values"]["fixture"]["limit"] == 7


def test_a_secret_setting_is_answered_as_true_and_kept(b: FixtureBackend) -> None:
    inner = {"user": {"type": "string"}, "key": {"type": "string", "x-secret": True}}
    properties = {
        "token": {"type": "string", "x-secret": True},
        "words": {"type": "string"},
        "login": {"type": "object", "properties": inner},
    }
    schema = SettingsSchema("hooks", "server", {"type": "object", "properties": properties})
    b.schemas = (*b.schemas, schema)
    login = {"user": "alice", "key": "k-123"}
    saved = b.settings_save("hooks", {"token": "t-123", "login": login}, None, PERSON)
    shown = {"token": True, "login": {"user": "alice", "key": True}}
    assert saved["values"]["hooks"] == shown
    assert b.settings()["values"]["hooks"] == shown
    # the page sends an object back without its secret, and other fields without the token
    b.settings_save("hooks", {"login": {"user": "bob"}, "words": "hi"}, None, PERSON)
    assert b.settings()["values"]["hooks"] == {
        "token": True,
        "words": "hi",
        "login": {"user": "bob", "key": True},
    }
    assert b.world.settings["hooks"]["login"]["key"] == "k-123"
    assert b.world.settings["hooks"]["token"] == "t-123"
    b.settings_save("hooks", {"token": ""}, None, PERSON)  # cleared
    assert "token" not in b.settings()["values"]["hooks"]


def test_timeline_scopes_windows_kinds_and_cursor(b: FixtureBackend) -> None:
    every = b.timeline(None, "", "", None, 1000)
    times = [e.ts for e in every.events]  # newest first
    assert len(times) > 200 and times == sorted(set(times), reverse=True) and not every.more
    oldest = times[::-1]
    ref = b.agent(KEYS["stream"]).card.ref
    for scope, check in (
        (ref, lambda e: e.ref == ref),
        ("group:g-docs", lambda e: e.group == "g-docs"),
        ("host:box2", lambda e: e.host == "box2"),
    ):
        found = b.timeline(scope, "", "", None, 1000).events
        assert found and all(check(e) for e in found)
    window = b.timeline(None, oldest[10], oldest[20], None, 1000)
    assert [e.ts for e in window.events] == oldest[10:20][::-1]
    kinds = b.timeline(None, "", "", ["agent.sent"], 1000).events
    assert kinds and {e.kind for e in kinds} == {"agent.sent"}
    walked, cursor = [], ""
    while True:
        page = b.timeline(None, "", "", None, 70, cursor=cursor)
        walked += [e.ts for e in page.events]
        if not page.more:
            break
        cursor = page.cursor
    assert walked == times
    for bad in ({"start": "yesterday"}, {"cursor": "yesterday"}):
        with pytest.raises(Refused):
            b.timeline(None, bad.get("start", ""), "", None, 10, cursor=bad.get("cursor", ""))
    with pytest.raises(NotFound):
        b.timeline("nobody", "", "", None, 10)


def test_what_happens_is_added_to_the_timeline_at_distinct_times(b: FixtureBackend) -> None:
    ref = b.agent(KEYS["marked"]).card.ref
    before = len(b.timeline(ref, "", "", None, 1000).events)
    b.act(ref, "send", {"text": "one"}, PERSON)
    after = b.timeline(ref, "", "", None, 1000).events
    events = after[: len(after) - before][::-1]
    assert [e.kind for e in events] == ["agent.state", "agent.sent"]
    assert events[0].ts != events[1].ts


def test_choices_directories_and_models(b: FixtureBackend) -> None:
    options = b.start_options()
    assert [h.name for h in options.hosts] == ["box1", "box2", "box3"]
    assert options.defaults == {"kind": "claude", "host": "box1", "cwd": "~"}
    found = b.complete_dir(host=None, path="~/src/d")
    assert found.dir == "~/src/" and found.entries == ("demo-project", "docs") and found.exists
    assert b.complete_dir(host="box2", path="/home/alice/").entries == ("src",)
    assert b.complete_dir(host=None, path="~").entries == ("src",)
    assert b.complete_dir(host=None, path="/nowhere/x").exists is False
    with pytest.raises(Refused):
        b.complete_dir(host=None, path="src")
    with pytest.raises(Refused):
        b.complete_dir(host="box3", path="~/")
    assert next(m.id for m in b.models(kind="claude")) == "opus"
    with pytest.raises(NotFound):
        b.models(kind="nope")
    assert [h.name for h in b.hosts()] == ["box1", "box2", "box3"]


def test_fault_switch(b: FixtureBackend) -> None:
    ref = b.agent(KEYS["marked"]).card.ref
    b.arm("act", "500", 2)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            b.act(ref, "send", {"text": "x"}, PERSON)
    assert b.act(ref, "send", {"text": "x"}, PERSON)["sent"]
    b.arm("transcript", "timeout")
    with pytest.raises(TimeoutError):
        b.transcript(ref)
    b.arm("act", "stale")
    with pytest.raises(Refused) as caught:
        b.act(ref, "send", {"text": "x"}, PERSON)
    assert caught.value.code == "stale" and set(caught.value.extra) == {"state", "state_since"}
    for method, error, count in (
        ("reset", "500", 1),
        ("find", "500", 1),
        ("subscribe", "500", 1),
        ("act", "boom", 1),
        ("act", "500", 0),
    ):
        with pytest.raises(Refused):
            b.arm(method, error, count)
    b.arm("fleet", "500")
    b.reset()
    b.fleet()  # a reset disarms
