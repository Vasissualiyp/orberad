"""A machine that takes longer to answer than a listing waits: lookups wait for its own answer,
what was changed there is seen at once, and the listing stays fast."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import fleet, inventory, node, route
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor, Agent, DeleteResult, HandoffSpec
from agentctl_core.testing.agents import FakeTmux, make_context

PERSON = Actor("cli", human=True)
EARLY_S = 0.05
SLOW_S = 0.5


def agent(host: str, ident: str, **fields) -> Agent:
    return Agent(key=f"claude-{ident}", host=host, kind="claude", **fields)


class Machines:
    """`node.call`: a dump tells what was there when it was asked, `delay` seconds later."""

    def __init__(self) -> None:
        self.records: dict[str, list[Agent]] = {"box2": [], "box3": []}
        self.delay = {"box2": SLOW_S, "box3": 0.0}
        self.replies: dict[str, dict] = {}
        self.dumps: list[str] = []
        self.closed = threading.Event()  # the test is over: nobody waits any more

    def __call__(self, host, op, payload, timeout=20.0):
        if op != "dump":
            return self.replies[payload.get("action", op)]
        self.dumps.append(host)
        answer = {"host": host, "records": to_dict(self.records[host])}
        self.closed.wait(self.delay[host])
        return answer


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clock = FakeClock()
    restore = records.use(make_context(tmp_path, tmux=FakeTmux(), clock=clock))
    confs = [HostConf("box1", local=True), HostConf("box2", "box2"), HostConf("box3", "box3")]
    far = Machines()
    monkeypatch.setattr(inventory, "hosts", lambda config=None: tuple(confs))
    monkeypatch.setattr(node, "call", far)
    monkeypatch.setattr(fleet, "EARLY_S", EARLY_S)
    for function in (fleet.host_data, fleet.records, fleet.snapshot):
        monkeypatch.setitem(function.__kwdefaults__, "wait", EARLY_S)
    fleet.forget()
    yield SimpleNamespace(clock=clock, confs=confs, far=far)
    far.closed.set()
    for done in list(fleet._flights.values()):
        assert done.wait(10)
    fleet.forget()
    restore()


def known(env, *recs: Agent) -> None:
    """box2 answered with `recs` a moment ago."""
    env.far.records["box2"] = list(recs)
    fleet.host_data(wait=10)
    env.clock.advance(1)


def test_a_ref_waits_for_the_first_answer_of_its_machine(env) -> None:
    env.far.records["box2"] = [agent("box2", "far")]
    assert route.resolve("box2/claude-far").key == "claude-far"


def test_a_ref_asks_its_own_machine_only(env) -> None:
    env.far.records["box3"] = [agent("box3", "near")]
    assert route.resolve("box3/claude-near").host == "box3"
    assert env.far.dumps == ["box3"]


@pytest.mark.parametrize("text", ["box2/claude-late", "claude-late", "builder"])
def test_what_is_newer_than_the_known_data_is_found(env, text) -> None:
    known(env, agent("box2", "far"))
    env.far.records["box2"].append(agent("box2", "late", name="builder"))
    assert route.resolve(text).key == "claude-late"


def test_an_answer_asked_for_before_the_question_is_not_enough(env) -> None:
    fleet.host_data()  # box2 is asked, and answers without the agent that starts meanwhile
    env.clock.advance(1)
    env.far.records["box2"] = [agent("box2", "far")]
    assert route.resolve("box2/claude-far").key == "claude-far"
    assert env.far.dumps.count("box2") == 2


def test_an_answer_overtaken_by_a_change_is_asked_for_again(env) -> None:
    fleet.host_data()
    fleet.touch("box2")
    env.far.records["box2"] = [agent("box2", "far")]
    assert route.resolve("box2/claude-far").key == "claude-far"


def test_not_found_is_said_from_a_fresh_answer(env) -> None:
    known(env, agent("box2", "far"))
    for text in ("box2/claude-none", "nobody"):
        asked = env.far.dumps.count("box2")
        with pytest.raises(NotFound):
            route.resolve(text)
        assert env.far.dumps.count("box2") == asked + 1
        env.clock.advance(1)


@pytest.mark.parametrize("text", ["box2/claude-none", "nobody"])
def test_a_machine_that_does_not_answer_is_named(env, text) -> None:
    env.far.delay["box2"] = 30
    env.confs[1] = replace(env.confs[1], timeout=0.3)
    started = time.monotonic()
    with pytest.raises(Refused, match=r"box2 did not answer within 0\.3 s") as caught:
        route.resolve(text)
    assert time.monotonic() - started < 5
    assert (caught.value.code, caught.value.extra["status"]) == ("host_down", "timeout")
    with pytest.raises(Refused, match="did not answer within 0 s"):
        route.resolve(text, wait=0)


def test_known_data_serves_unless_its_age_was_set(env) -> None:
    known(env, agent("box2", "far"))
    env.far.delay["box2"] = 30
    env.confs[1] = replace(env.confs[1], timeout=0.3)
    env.clock.advance(100)
    assert route.resolve("box2/claude-far").key == "claude-far"
    for text in ("box2/claude-far", "claude-far"):
        with pytest.raises(Refused, match="did not answer"):
            route.resolve(text, max_age=0)


def test_a_name_found_elsewhere_does_not_wait_for_a_hanging_machine(env) -> None:
    fleet.host_data(wait=10)
    env.clock.advance(1)
    env.far.delay["box2"] = 30
    env.far.records["box3"] = [agent("box3", "near", name="builder")]
    started = time.monotonic()
    assert route.resolve("builder").host == "box3"
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    ("change", "status"), [({"mode": "off"}, "off"), ({"error": "bad ssh"}, "config")]
)
def test_a_machine_that_is_never_asked_is_not_a_missing_agent(env, change, status) -> None:
    env.confs[1] = replace(env.confs[1], **change)
    with pytest.raises(Refused) as caught:
        route.resolve("box2/claude-far")
    assert caught.value.extra["status"] == status
    with pytest.raises(NotFound):
        route.resolve("nobody")
    assert "box2" not in env.far.dumps


def cards() -> dict:
    started = time.monotonic()
    shown = {c.ref: c for c in fleet.snapshot(all=True).cards}
    assert time.monotonic() - started < SLOW_S  # the listing waits for nobody
    return shown


def test_the_list_shows_a_change_before_the_machine_is_asked_again(env) -> None:
    known(env, agent("box2", "far", rev=3))
    env.far.delay["box2"] = 30
    after = agent("box2", "far", rev=4, label="changed")
    env.far.replies["set_user_fields"] = {"agent": to_dict(after)}
    route.set_user_fields("box2/claude-far", {"label": "changed"}, actor=PERSON)
    assert cards()["box2/claude-far"].title == "changed"


def test_what_was_deleted_leaves_the_list_at_once(env) -> None:
    known(env, *(agent("box2", name, state="dead") for name in ("one", "two", "three")))
    env.far.replies["delete"] = {}
    route.delete("box2/claude-one", actor=PERSON)
    del env.far.records["box2"][0]
    assert set(cards()) == {"box2/claude-two", "box2/claude-three"}
    results = [DeleteResult("box2/claude-two", True, True)]
    env.far.replies["delete_dead"] = {"results": to_dict(results)}
    route.delete_dead(["box2/claude-two"], actor=PERSON)
    assert set(cards()) == {"box2/claude-three"}


def test_a_late_answer_does_not_undo_a_newer_one(env) -> None:
    known(env, agent("box2", "far", rev=5, label="newer"))
    fleet.remember(agent("box2", "far", rev=4, label="older"))
    assert cards()["box2/claude-far"].title == "newer"


def test_an_agent_started_there_is_listed_at_once(env) -> None:
    known(env, agent("box2", "far"))
    env.far.replies["handoff"] = {"agent": to_dict(agent("box2", "new"))}
    route.handoff("box2/claude-far", HandoffSpec(), actor=PERSON)
    assert set(cards()) == {"box2/claude-far", "box2/claude-new"}
