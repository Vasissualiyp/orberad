import logging

import pytest

from agentctl_core.kernel.contrib import CardField
from agentctl_core.model.types import Agent
from agentctl_core.web import cardfields
from agentctl_core.web.cardfields import CardFields


def make_agent(key: str = "fake-1", rev: int = 1) -> Agent:
    return Agent(v=1, rev=rev, key=key, host="box1", kind="fake")


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_values_are_kept_until_the_record_changes() -> None:
    calls = []

    def field(rec):
        calls.append(rec.rev)
        return {"n": len(calls)}

    fields = CardFields([CardField("a", field), CardField("none", lambda rec: None)])
    one, other = make_agent(key="fake-1", rev=1), make_agent(key="fake-2", rev=1)
    assert fields.of(one) == {"a": {"n": 1}} == fields.of(one)
    assert fields.of(other) == {"a": {"n": 2}}
    assert fields.of(make_agent(key="fake-1", rev=2)) == {"a": {"n": 3}}
    assert calls == [1, 1, 2]
    assert CardFields().of(one) == {}


@pytest.mark.parametrize(
    "bad", [lambda rec: 1 / 0, lambda rec: ["a list"], lambda rec: {"x": object()}]
)
def test_a_field_that_fails_is_left_out_and_logged(bad, caplog) -> None:
    fields = CardFields([CardField("bad", bad), CardField("good", lambda rec: {"ok": True})])
    rec = make_agent(rev=1)
    with caplog.at_level(logging.WARNING, logger="actl"):
        assert fields.of(rec) == {"good": {"ok": True}} == fields.of(rec)
    assert len([r for r in caplog.records if "card field bad" in r.getMessage()]) == 1


def test_a_field_over_its_budget_is_left_out_and_logged(caplog) -> None:
    clock = Clock()

    def slow(rec):
        clock.now += 0.03
        return {"late": True}

    fields = CardFields(
        [CardField("slow", slow), CardField("allowed", slow, budget_ms=50)], clock=clock
    )
    with caplog.at_level(logging.WARNING, logger="actl"):
        assert fields.of(make_agent(rev=1)) == {"allowed": {"late": True}}
    assert "card field slow skipped" in caplog.text


def test_only_so_many_agents_are_remembered(monkeypatch) -> None:
    monkeypatch.setattr(cardfields, "REMEMBER", 2)
    calls = []
    fields = CardFields([CardField("a", lambda rec: calls.append(rec.key))])
    for key in ("fake-1", "fake-2", "fake-3", "fake-3", "fake-1"):
        fields.of(make_agent(key=key))
    assert calls == ["fake-1", "fake-2", "fake-3", "fake-1"]
