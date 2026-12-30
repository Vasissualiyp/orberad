"""A route that changes who can sign in needs a fresh proof."""

import json
from types import SimpleNamespace

from agentctl_core.kernel.contrib import Policy
from agentctl_core.testing.web import exchange, fake_context, signed_in
from agentctl_core.web.pipeline import session, stepup

ASKS = Policy(step_up=True)


def _exchange(*, fresh: bool, policy: Policy = ASKS, **fields):
    seen = []

    def methods(ctx):
        seen.append(ctx)
        return ["passkey", "code"]

    context = fake_context(login=SimpleNamespace(step_up_methods=methods), **fields)
    ex = exchange("POST", policy=policy, context=context)
    ex.origin = "http://localhost:8790"
    signed_in(ex, fresh=fresh)
    assert session.stage(ex) is None
    return ex, seen


def test_without_a_fresh_proof_the_answer_names_the_ways_to_give_one() -> None:
    ex, seen = _exchange(fresh=False)
    response = stepup.stage(ex)
    assert response.status == 403
    assert json.loads(response.body) == {
        "error": "confirm it is you",
        "code": "step_up",
        "methods": ["passkey", "code"],
        "window": ex.app.auth.stepup.window,  # the dialog says how long a proof lasts
    }
    assert seen[0].rp_id == "localhost"


def test_a_fresh_proof_passes_until_it_runs_out_or_is_forgotten() -> None:
    ex, _ = _exchange(fresh=True)
    assert stepup.stage(ex) is None
    ex.app.clock.advance(600)
    assert stepup.stage(ex).status == 403
    ex, _ = _exchange(fresh=True)
    ex.app.auth.stepup.forget(ex.device.id)
    assert stepup.stage(ex).status == 403


def test_routes_without_the_mark_ask_for_nothing() -> None:
    ex, _ = _exchange(fresh=False, policy=Policy())
    assert stepup.stage(ex) is None


def test_a_server_without_auth_refuses_every_such_route() -> None:
    ex, seen = _exchange(fresh=True)
    ex.app.auth = None
    response = stepup.stage(ex)
    assert response.status == 403 and json.loads(response.body)["methods"] == []
    assert seen == []


def test_no_device_is_no_proof() -> None:
    ex, _ = _exchange(fresh=True)
    ex.device = None
    assert stepup.stage(ex).status == 403


def test_the_setup_device_counts_only_during_setup() -> None:
    ex, _ = _exchange(fresh=False)
    ex.device = SimpleNamespace(id="setup", role="owner")
    assert stepup.stage(ex).status == 403
    ex.app.auth.setup = SimpleNamespace(state="paired")
    assert stepup.stage(ex) is None
