"""core.host_fields: a plugin's values on the rows of the hosts board."""

from __future__ import annotations

import logging

import pytest

from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.contrib import HostField
from agentctl_core.kernel.corepoints import define_core_points
from agentctl_core.kernel.errors import PointError
from agentctl_core.kernel.points import Points
from agentctl_core.model.types import HostRow
from agentctl_core.web.hostfields import HostFields


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def conf_of(name: str) -> HostConf:
    return HostConf(name, ssh=f"alice@{name}.example.com")


def test_values_go_under_x_and_are_kept_while_the_row_is_the_same() -> None:
    calls = []

    def via(conf, row):
        calls.append((conf.ssh, row.name))
        return {"via": "box1", "socket": True}

    fields = HostFields([HostField("ssh-gateways", via)])
    row = HostRow("box2", age_s=1.0, x={"status": "ok"})
    first = fields.apply([row], conf_of)[0]
    assert first.x == {"status": "ok", "ssh-gateways": {"via": "box1", "socket": True}}
    fields.apply([HostRow("box2", age_s=9.0, x={"status": "ok"})], conf_of)  # only older
    assert calls == [("alice@box2.example.com", "box2")]
    fields.apply([HostRow("box2", up=False, x={"status": "timeout"})], conf_of)
    assert len(calls) == 2
    assert HostFields().apply([row], conf_of) == (row,)


@pytest.mark.parametrize(
    "bad", [lambda c, r: 1 / 0, lambda c, r: ["x"], lambda c, r: {"o": object()}]
)
def test_a_failing_field_is_left_out_and_logged(bad, caplog) -> None:
    fields = HostFields([HostField("p", bad), HostField("q", lambda c, r: {"n": 1})])
    with caplog.at_level(logging.ERROR):
        row = fields.apply([HostRow("box2")], conf_of)[0]
    assert row.x == {"q": {"n": 1}}
    assert "host field p failed for box2" in caplog.text


def test_a_slow_field_is_left_out(caplog) -> None:
    clock = Clock()

    def slow(conf, row):
        clock.now += 0.05
        return {"n": 1}

    fields = HostFields([HostField("p", slow, budget_ms=20)], clock=clock)
    with caplog.at_level(logging.WARNING):
        assert fields.apply([HostRow("box2")], conf_of)[0].x == {}
    assert "skipped for box2" in caplog.text


def test_ids_of_plugins_carry_their_owner_and_never_take_cores() -> None:
    points = Points()
    define_core_points(points)
    points.contribute("core.host_fields", HostField("ssh-gateways", print), owner="ssh-gateways")
    points.contribute(
        "core.host_fields", HostField("ssh-gateways.via", print), owner="ssh-gateways"
    )
    for bad in ("other", "ssh-gatewaysx", "status"):
        with pytest.raises(PointError):
            points.contribute("core.host_fields", HostField(bad, print), owner="ssh-gateways")
    with pytest.raises(PointError):
        points.contribute("core.host_fields", HostField("bad", print), owner="core")
