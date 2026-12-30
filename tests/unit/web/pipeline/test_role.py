from types import SimpleNamespace

import pytest

from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange
from agentctl_core.web.pipeline import role


def _run(method: str, policy: Policy, device: str | None = "owner", **headers):
    ex = exchange(method, policy=policy, headers=headers)
    ex.device = SimpleNamespace(id="abcd1234", role=device) if device else None
    return ex, role.stage(ex)


@pytest.mark.parametrize(
    ("method", "needs", "device", "status"),
    [
        ("POST", "owner", "owner", None),
        ("POST", "owner", "viewer", 403),
        ("DELETE", "owner", "viewer", 403),
        ("POST", "viewer", "viewer", None),
        ("POST", "public", "viewer", None),
        ("GET", "owner", "viewer", 403),
        ("HEAD", "owner", "viewer", 403),
        ("GET", "public", None, None),
        ("GET", "viewer", "viewer", None),
    ],
)
def test_the_role_table(method: str, needs: str, device: str | None, status: int | None) -> None:
    _, response = _run(method, Policy(role=needs), device)
    assert (response.status if response else None) == status
    if status:
        assert b'"viewer"' in response.body


def test_the_actor_of_a_plain_request() -> None:
    ex, response = _run("POST", Policy(), "owner")
    assert response is None
    actor = ex.actor
    assert (actor.surface, actor.human, actor.device, actor.role) == (
        "web",
        False,
        "abcd1234",
        "owner",
    )
    ex, _ = _run("POST", Policy(role="public"), None)
    assert (ex.actor.device, ex.actor.role) == (None, "viewer")


def test_a_human_action_needs_the_mark() -> None:
    human = Policy(human=True)
    _, response = _run("POST", human)
    assert response.status == 403 and b'"human_only"' in response.body
    _, response = _run("POST", human, **{"x-actl-via": "script"})
    assert response.status == 403
    ex, response = _run("POST", human, **{"x-actl-via": "key"})
    assert response is None and ex.actor.human and ex.actor.via == "key"
    ex = exchange("POST", policy=human)
    ex.device = SimpleNamespace(id="abcd1234", role="owner")
    assert role.needs_body(ex)
    ex.json = {"via": "click"}
    assert role.stage(ex) is None and ex.actor.via == "click"
