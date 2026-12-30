from __future__ import annotations

import itertools

from agentctl_core.timeline.lanes import MAX_MARKS, PRIORITY, RES_STEPS, build, pick_res

A, B = "box1/fake-a", "box2/fake-b"


def run(states=(), before=None, marks=(), *, end=600, now=10_000, res=None, start=0) -> dict:
    return build(
        [(start + t, ref, n, word) for n, (t, ref, word) in enumerate(states)],
        before or {},
        [(start + t, ref, kind, ident) for t, ref, kind, ident in marks],
        start=start,
        end=start + end,
        now=start + now,
        res=res,
    )


def segs(found: dict, ref: str = A) -> list:
    return next(lane["segs"] for lane in found["lanes"] if lane["ref"] == ref)


def test_resolution() -> None:
    assert pick_res(600) == 10 and pick_res(86400) == 60 and pick_res(7 * 86400) == 900
    assert pick_res(600, 60) == 60 and pick_res(600, 100) == 300 and pick_res(86400, 10) == 60
    assert pick_res(400 * 86400) == RES_STEPS[-1] and pick_res(600, 10**6) == RES_STEPS[-1]


def test_segments_follow_the_rows() -> None:
    found = run([(0, A, "working"), (540, A, "needs_permission")], now=600)
    assert segs(found) == [[0, 540, "working"], [540, 60, "needs_permission"]]
    assert found["res"] == 10 and found["stale"] == [] and not found["truncated"]
    (lane,) = found["lanes"]
    assert lane["host"] == "box1" and lane["group"] is None and lane["gone"] is False


def test_a_short_prompt_survives_a_coarse_zoom() -> None:
    states = [(0, A, "working"), (5000, A, "needs_permission"), (5020, A, "working")]
    found = run(states, end=86400, now=86400, res=3600)
    assert segs(found) == [
        [0, 3600, "working"],
        [3600, 3600, "needs_permission"],
        [7200, 79200, "working"],
    ]


def test_the_priority_order() -> None:
    assert PRIORITY == ("needs_permission", "waiting_input", "error", "limited", "working",
                        "background", "done", "idle", "dead")  # fmt: skip
    for urgent, other in itertools.pairwise(PRIORITY[:-1]):
        for first, second in ((urgent, other), (other, urgent)):
            found = run([(0, A, first), (5, A, second), (8, A, "dead")], end=600)
            assert segs(found)[0][2] == urgent


def test_the_open_segment_ends_now_and_dead_closes() -> None:
    assert segs(run([(100, A, "working")], end=600, now=203)) == [[100, 103, "working"]]
    closed = run([(100, A, "working"), (200, A, "dead")])
    assert segs(closed) == [[100, 100, "working"]]
    again = run([(0, A, "working"), (100, A, "dead"), (300, A, "idle")], end=600)
    assert segs(again) == [[0, 100, "working"], [300, 300, "idle"]]


def test_the_state_before_the_window() -> None:
    found = run([(300, A, "done")], {A: "working", B: "dead"}, start=1000)
    assert segs(found) == [[0, 300, "working"], [300, 300, "done"]]
    assert [lane["ref"] for lane in found["lanes"]] == [A]
    assert segs(run(before={A: "idle"})) == [[0, 600, "idle"]]


def test_the_window_clips() -> None:
    found = run([(-50, A, "working"), (900, A, "done")], end=600)
    assert segs(found) == [[0, 600, "working"]]
    assert run([(0, A, "working")], now=-5)["lanes"] == []
    marks = [(-1, A, "agent.sent", "i1"), (600, A, "agent.sent", "i2")]
    assert run([(0, A, "idle")], marks=marks)["lanes"][0]["marks"] == []


def test_marks_collapse_with_counts() -> None:
    marks = [
        (601, A, "agent.sent", "box1:d:2"),
        (600, A, "agent.sent", "box1:d:1"),
        (602, A, "agent.renamed", "box1:d:3"),
        (700, A, "agent.sent", "box1:d:4"),
        (5, "box1/fake-unknown", "agent.sent", "box1:d:5"),
    ]
    (lane,) = run([(0, A, "working")], marks=marks, end=800)["lanes"]
    assert lane["marks"] == [
        [600, "agent.sent", 2, "box1:d:1"],
        [600, "agent.renamed", 1, "box1:d:3"],
        [700, "agent.sent", 1, "box1:d:4"],
    ]


def test_too_many_marks_coarsen_then_truncate() -> None:
    marks = [(n * 10, A, f"k{k}", f"i{n}-{k}") for n in range(1000) for k in range(5)]
    found = run([(0, A, "working")], marks=marks, end=10_000, now=10_000, res=10)
    # only the markers are coarsened: the segments stay at the step asked for
    assert found["res"] == 10 and found["mark_res"] == 60 and not found["truncated"]
    assert len(found["lanes"][0]["marks"]) <= MAX_MARKS < len(marks)
    days = MAX_MARKS + 7
    many = [(n * 86400, A, "agent.sent", f"i{n}") for n in range(days)]
    found = run([(0, A, "working")], marks=many, end=days * 86400, now=days * 86400)
    assert found["truncated"] and found["mark_res"] == RES_STEPS[-1]
    assert len(found["lanes"][0]["marks"]) == MAX_MARKS


def test_before_any_mark_is_left_out_a_bucket_keeps_one_kind_with_the_count_of_all() -> None:
    many = [(5, A, f"k{n}", f"i{n}") for n in range(MAX_MARKS + 7)]
    many += [(6, A, "agent.sent", "sent"), (7, A, "x.sample.ping", "ping")]
    found = run([(0, A, "working")], marks=many)
    assert not found["truncated"] and found["res"] < 60
    assert found["lanes"][0]["marks"] == [[0, "agent.sent", MAX_MARKS + 9, "sent"]]


def test_two_hosts_are_two_lanes_in_order_of_appearance() -> None:
    found = run([(200, A, "working"), (100, B, "idle")])
    assert [(x["ref"], x["host"]) for x in found["lanes"]] == [(B, "box2"), (A, "box1")]


def test_of_the_states_of_one_moment_the_last_written_holds() -> None:
    # as the index gives them: by word within one moment, with their write order
    states = [(10, A, 3, "idle"), (10, A, 1, "needs_permission"), (10, A, 2, "working")]
    found = build(states, {}, [], start=0, end=600, now=600, res=10)
    (lane,) = found["lanes"]
    assert lane["segs"][0][:2] == [10, 10] and lane["segs"][0][2] == "needs_permission"
    assert lane["segs"][-1][2] == "idle" and lane["segs"][-1][0] + lane["segs"][-1][1] == 600
