"""Frame text, fleet deltas and turn tracking."""

import json

from agentctl_core.model.types import Card, Fleet, GroupRow, HostRow, Turn, TurnPage
from agentctl_core.web.sse import frames


def card(ref: str, **more) -> Card:
    host, key = ref.split("/")
    return Card(ref, host, key, key, "fake", "idle", "idle", "t", **more)


def fleet(*cards: Card, rev: int = 1, **more) -> Fleet:
    return Fleet(cards, rev=rev, epoch="abc", **more)


def test_frame_text():
    out = frames.frame("fleet", {"a": "x\ny\u2028z\u2029"}, "abc.4")
    lines = out.split("\n")
    assert lines[:2] == ["id: abc.4", "event: fleet"] and lines[-2:] == ["", ""]
    assert len(lines) == 5 and "\u2028" not in out and "\u2029" not in out
    assert json.loads(lines[2].removeprefix("data: ")) == {"a": "x\ny\u2028z\u2029"}
    assert frames.frame("hello", {}) == "event: hello\ndata: {}\n\n"
    assert frames.RETRY == "retry: 3000\n\n" and frames.KEEPALIVE == ": keepalive\n\n"


def test_delta_of_cards():
    old = frames.View.of(fleet(card("box1/a"), card("box1/b"), card("box1/s", main=False)))
    new = frames.View.of(
        fleet(card("box1/a", title="new"), card("box1/b", main=False), card("box1/c"), rev=2)
    )
    every, main = frames.delta(old, new)
    assert [c["ref"] for c in every["upsert"]] == ["box1/a", "box1/b", "box1/c"]
    assert every["remove"] == ["box1/s"] and every["hidden_count"] == 0 and every["rev"] == 2
    assert [c["ref"] for c in main["upsert"]] == ["box1/a", "box1/c"]
    assert main["remove"] == ["box1/b"]  # it stopped being main; box1/s was never shown
    assert main["hidden_count"] == 1
    assert frames.delta(new, new) is None


def test_delta_ignores_the_age_of_hosts():
    one = frames.View.of(fleet(hosts=(HostRow("box1", age_s=1.0),)))
    two = frames.View.of(fleet(hosts=(HostRow("box1", age_s=9.0),), rev=2))
    assert frames.delta(one, two) is None
    down = frames.View.of(fleet(hosts=(HostRow("box1", up=False),), rev=3))
    every, _ = frames.delta(one, down)
    assert every["hosts_changed"][0]["up"] is False and "groups" not in every


def test_a_delta_carries_only_the_groups_and_hosts_that_changed():
    hosts = (HostRow("box1"), HostRow("box2"))
    groups = (GroupRow("g1", "one", 39, "#00afff"), GroupRow("g2", "two", 141, "#af87ff"))
    old = frames.View.of(fleet(hosts=hosts, groups=groups))
    counted = (groups[0], GroupRow("g2", "two", 141, "#af87ff", counts={"working": 1}))
    every, _ = frames.delta(old, frames.View.of(fleet(hosts=hosts, groups=counted, rev=2)))
    assert [row["id"] for row in every["groups_changed"]] == ["g2"]
    assert "groups" not in every and "hosts" not in every and "hosts_changed" not in every
    # a group that comes, goes or moves sends them all, in their order
    again = (*groups, GroupRow("g3", "three", 214, "#ffaf00"))
    every, _ = frames.delta(old, frames.View.of(fleet(hosts=hosts, groups=again, rev=3)))
    assert [row["id"] for row in every["groups"]] == ["g1", "g2", "g3"]
    assert "groups_changed" not in every


def test_snapshot():
    view = frames.View.of(fleet(card("box1/a"), card("box1/s", main=False), rev=5))
    main = view.snapshot(False)
    assert main["snapshot"] and [c["ref"] for c in main["upsert"]] == ["box1/a"]
    assert main["hidden_count"] == 1 and main["rev"] == 5 and "hosts" in main
    assert len(view.snapshot(True)["upsert"]) == 2 and view.snapshot(True)["hidden_count"] == 0
    same = view.snapshot(False, same=True)
    assert same["same"] and same["upsert"] == [] and "hosts" not in same


def test_turns_are_rendered_by_role():
    assert frames.turn_dict(Turn("t", text="**a**"))["html"] == "<p><strong>a</strong></p>"
    patch = frames.turn_dict(Turn("t", role="tool", text="@@ -1 +1 @@\n-a\n+b"))["html"]
    assert 'class="diff-add"' in patch
    plain = frames.turn_dict(Turn("t", role="tool", text="**a**\n```\n<b>"))["html"]
    captured = frames.turn_dict(Turn("s", role="event", marker="screen", text="**a**"))["html"]
    assert captured == '<div class="ansi scr"><p>**a**</p></div>'
    assert plain.startswith("<pre><code>**a**") and "&lt;b&gt;" in plain


def test_track_publishes_only_what_is_new_or_changed():
    track = frames.Track()
    first = TurnPage((Turn("1", text="a"), Turn("2", text="b")), cursor="c1")
    assert [t["id"] for t in track.take(first, keep=10)] == ["1", "2"]
    again = TurnPage((Turn("2", text="b"),), cursor="c2")
    assert track.take(again, keep=10) == [] and track.cursor == "c2"
    grown = TurnPage((Turn("2", text="bb"), Turn("3")), cursor="c3")
    assert [t["id"] for t in track.take(grown, keep=10)] == ["2", "3"]
    reset = TurnPage((Turn("2", text="bb"),), cursor="c4", reset=True)
    assert [t["id"] for t in track.take(reset, keep=10)] == ["2"]
    track.take(TurnPage((Turn("4"), Turn("5"), Turn("6")), cursor="c5"), keep=2)
    assert list(track.seen) == ["5", "6"]
