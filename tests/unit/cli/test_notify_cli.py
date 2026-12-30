"""`actl notify`: the devices and a test push, without a server."""

import io
import json

import pytest

from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Identity
from agentctl_core.cli import main
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths
from agentctl_core.notify import contrib, store
from agentctl_core.testing.fakepush import FakePush


@pytest.fixture
def booted(monkeypatch):
    monkeypatch.setenv("ACTL_PUSH_LOOPBACK", "1")
    paths = Paths.from_env()
    paths.ensure()
    out = boot([CorePoints(), contrib.Notify()], paths=paths, config=config.Config({}))
    yield out
    out.bus.close()


@pytest.fixture
def push():
    with FakePush() as fake:
        yield fake


def run(booted, *args):
    out, err = io.StringIO(), io.StringIO()
    status = main.run(["notify", *args], booted, out, err)
    return status, out.getvalue(), err.getvalue()


def pair(booted, name, push=None):
    sessions = SessionStore(booted.paths)
    identity = Identity("pair", "pair:test")
    device = sessions.issue(identity, name=name, role="owner", method="pair")[1].id
    if push:
        _, p256dh, auth = push.browser_keys()
        sub = {"endpoint": push.endpoint(device), "keys": {"p256dh": p256dh, "auth": auth}}
        store.PushStore(booted.paths).subscribe(device, sub, "test")
    return device


def test_devices_show_no_endpoint(booted, push):
    phone, desk = pair(booted, "phone", push), pair(booted, "desk")
    status, text, _ = run(booted, "devices")
    assert status == 0
    head, *rows = text.splitlines()
    assert head.split() == ["device", "name", "service", "last_ok", "fails", "kinds-on"]
    assert len(rows) == 2 and any(r.split()[:3] == [desk, "desk", "-"] for r in rows)
    assert "/push/" not in text
    status, text, _ = run(booted, "devices", "--json")
    found = {row["device"]: row for row in json.loads(text)["devices"]}
    assert found[phone]["service"] == "other" and "/push/" not in text
    assert "done" in found[phone]["kinds_on"] and "limited" not in found[phone]["kinds_on"]


def test_a_test_push_to_all_or_one(booted, push):
    phone, desk = pair(booted, "phone", push), pair(booted, "desk")
    status, text, _ = run(booted, "test")
    assert (status, text) == (0, f"{phone}  sent\n")
    assert len(push.received) == 1
    status, text, _ = run(booted, "test", desk)
    assert status == 1 and "not subscribed" in text
    push.status = 410
    status, text, _ = run(booted, "test", phone, "--json")
    assert status == 1
    assert json.loads(text)["results"][0] == {
        "device": phone,
        "status": 410,
        "ok": False,
        "dropped": True,
    }


def test_nobody_to_test_and_an_unknown_device(booted):
    assert run(booted, "test")[:2] == (1, "no device has push notifications on\n")
    status, _, err = run(booted, "test", "0badc0de")
    assert status == 4 and "no device" in err
