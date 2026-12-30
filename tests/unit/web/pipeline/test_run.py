"""The order of the stages."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from agentctl_core.auth import csrf
from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.testing.web import exchange, fake_context, signed_in
from agentctl_core.web import bodies
from agentctl_core.web.pipeline import run


def _go(method, *, headers, policy=None, path="/api/thing", match=None, data=b""):
    context = fake_context(public_url=None)
    ex = exchange(method, path, headers=headers, context=context, policy=policy)
    token = signed_in(ex)
    sent = {**ex.headers}
    sent[csrf.HEADER] = sent.get(csrf.HEADER) or csrf.token_for(token)
    object.__setattr__(ex.scope, "headers", sent)
    object.__setattr__(ex.scope.shared, "executor", ThreadPoolExecutor(1))
    calls = []
    route = Route(method, path, calls.append, policy or Policy())

    async def receive():
        calls.append("read")
        return {"type": "http.request", "body": data, "more_body": False}

    body = bodies.BodyReader(receive, limit=100, timeout=1)
    response = asyncio.run(run.run(ex.scope, match or run.Match(route), body, context))
    return response, calls


def test_a_bad_host_wins_over_everything() -> None:
    response, _ = _go("POST", headers={"host": "example.com"})
    assert response.status == 421 and "content-security-policy" in response.headers


def test_an_unknown_path_or_method() -> None:
    assert _go("GET", headers={}, match=run.Match(status=404))[0].status == 404
    response, _ = _go("GET", headers={}, match=run.Match(status=405, allow=("POST",)))
    assert (response.status, response.headers["allow"]) == (405, "POST")


def test_the_body_is_not_read_for_a_refused_request() -> None:
    headers = {"content-length": "2", "origin": "http://evil.example.com"}
    response, calls = _go("POST", headers=headers, data=b"{}")
    assert response.status == 403 and calls == []


def test_the_body_reaches_the_handler_parsed() -> None:
    headers = {"content-length": "2", "origin": "http://127.0.0.1:8790"}
    response, calls = _go("POST", headers=headers, data=b"{}")
    assert response.status == 204
    assert calls[0] == "read" and calls[1].json == {}


def test_a_body_that_is_not_an_object_is_400() -> None:
    headers = {"content-length": "2", "origin": "http://127.0.0.1:8790"}
    response, calls = _go("POST", headers=headers, data=b"[]")
    assert response.status == 400 and calls == ["read"]


def test_the_mark_in_the_body_counts_for_a_human_action() -> None:
    headers = {"content-length": "15", "origin": "http://127.0.0.1:8790"}
    response, calls = _go(
        "POST", headers=headers, policy=Policy(human=True), data=b'{"via":"click"}'
    )
    assert response.status == 204 and calls[1].actor.human


def test_a_delete_without_a_body_needs_none() -> None:
    response, calls = _go("DELETE", headers={"origin": "http://127.0.0.1:8790"})
    assert response.status == 204 and calls[0].json is None
