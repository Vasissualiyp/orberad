"""What every login provider must satisfy. Subclass it in a test and give a `provider` fixture:

    class TestMine(LoginProviderContract):
        @pytest.fixture
        def provider(self):
            return MyProvider(...)

A provider is given the context and the request body and nothing else. A provider whose answers
work once also gives a `valid_login` fixture: a fresh body that `verify` accepts, such as

    @pytest.fixture
    def valid_login(self, provider, ctx):
        started = provider.begin(ctx, {"purpose": "login"})
        return {"purpose": "login", "attempt": started["attempt"], ...}
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

import pytest

from agentctl_core.auth.challenges import ChallengeStore
from agentctl_core.auth.types import PURPOSES, Availability, LoginContext
from agentctl_core.kernel.errors import Denied

KINDS = ("code", "credential", "ambient", "redirect")
FORBIDDEN_TYPES = ("SessionStore", "Pairing", "Identities", "LoginService")


def _reachable(obj: object, depth: int, seen: set[int]) -> list[object]:
    """Objects a provider holds, followed through attributes and containers."""
    if id(obj) in seen or depth < 0:
        return []
    seen.add(id(obj))
    if isinstance(obj, Mapping):
        children = list(obj.values())
    elif isinstance(obj, (list, tuple, set, frozenset)):
        children = list(obj)
    else:
        children = list(getattr(obj, "__dict__", {}).values())
        children += [
            getattr(obj, name, None)
            for cls in type(obj).__mro__
            for name in getattr(cls, "__slots__", ())
        ]
        children.append(getattr(obj, "__self__", None))
    found = [obj]
    for child in children:
        found += _reachable(child, depth - 1, seen)
    return found


class LoginProviderContract:
    @pytest.fixture
    def provider(self) -> Any:
        raise NotImplementedError("give a `provider` fixture")

    @pytest.fixture
    def ctx(self) -> LoginContext:
        return LoginContext(
            public_origin="http://localhost:8790",
            secure=True,
            rp_id="localhost",
            listener="default",
            trust="none",
            client="127.0.0.1",
        )

    @pytest.fixture
    def valid_login(self, provider: Any, ctx: LoginContext) -> Mapping[str, Any]:
        pytest.skip("no `valid_login` fixture")

    def test_attributes(self, provider: Any) -> None:
        assert isinstance(provider.id, str)
        assert provider.id
        assert provider.id != "pair"
        assert isinstance(provider.label, str)
        assert provider.label
        assert provider.kind in KINDS
        assert isinstance(provider.needs, frozenset)
        assert all(isinstance(need, str) for need in provider.needs)
        assert isinstance(provider.settings, Mapping)

    def test_available_returns_availability(self, provider: Any, ctx: LoginContext) -> None:
        state = provider.available(ctx)
        assert isinstance(state, Availability)
        assert state.ok or state.reason, "say why a method is not available"

    def test_empty_body_is_denied(self, provider: Any, ctx: LoginContext) -> None:
        with pytest.raises(Denied):
            provider.verify(ctx, {})

    def test_begin_returns_a_dict(self, provider: Any, ctx: LoginContext) -> None:
        assert isinstance(provider.begin(ctx, {}), dict)

    @pytest.mark.parametrize("purpose", PURPOSES)
    def test_begin_answers_every_purpose_or_refuses(
        self, provider: Any, ctx: LoginContext, purpose: str
    ) -> None:
        try:
            answer = provider.begin(ctx, {"purpose": purpose})
        except Denied:
            return
        assert isinstance(answer, dict)

    def test_a_login_works_once(
        self, provider: Any, ctx: LoginContext, valid_login: Mapping[str, Any]
    ) -> None:
        identity = provider.verify(ctx, valid_login)
        assert identity.provider == provider.id
        assert identity.subject
        with pytest.raises(Denied):
            provider.verify(ctx, valid_login)

    def test_an_answer_for_another_purpose_is_denied(
        self, provider: Any, ctx: LoginContext, valid_login: Mapping[str, Any]
    ) -> None:
        # begun for a login: it enrols nothing
        with pytest.raises(Denied):
            provider.verify(ctx, {**valid_login, "purpose": "enrol"})

    def test_its_challenges_are_its_own(self, provider: Any) -> None:
        held = [o for o in _reachable(provider, 4, set()) if isinstance(o, ChallengeStore)]
        module = sys.modules[type(provider).__module__]
        shared = list(vars(module).values())
        shared += [value for cls in type(provider).__mro__ for value in vars(cls).values()]
        assert not [s for s in held if any(s is value for value in shared)]

    def test_cannot_reach_the_sessions(self, provider: Any) -> None:
        names = {
            cls.__name__
            for obj in _reachable(provider, 4, set())
            for cls in type(obj).__mro__
            if cls.__module__.startswith("agentctl_core.auth")
        }
        assert not names & set(FORBIDDEN_TYPES)
