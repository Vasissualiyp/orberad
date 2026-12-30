from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from tests.integration.exposure.softauthn import Authenticator

from agentctl_core.auth.challenges import ChallengeStore
from agentctl_core.auth.passkey import PasskeyProvider
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.auth.types import Availability, Identity, LoginContext, Subject
from agentctl_core.kernel.errors import Denied
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.login_contract import LoginProviderContract


class StaticProvider:
    """Accepts one fixed word; only for tests."""

    id = "static"
    label = "Static"
    kind = "credential"
    needs: frozenset[str] = frozenset()
    settings: Mapping[str, Any] = {"type": "object"}

    def available(self, ctx: LoginContext) -> Availability:
        return Availability(True)

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]:
        return {}

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        if body.get("word") != "open":
            raise Denied("bad_word")
        return Identity(self.id, "only", amr=("pwd",))

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject:
        return Subject(self.id, "only")

    def forget(self, subject: Subject) -> None:
        return None


class TestStaticProvider(LoginProviderContract):
    @pytest.fixture
    def provider(self) -> StaticProvider:
        return StaticProvider()


def test_contract_catches_a_provider_holding_the_sessions() -> None:
    provider = StaticProvider()
    provider.helpers = {"all": [SessionStore(Paths.from_env())]}  # type: ignore[attr-defined]
    with pytest.raises(AssertionError):
        LoginProviderContract().test_cannot_reach_the_sessions(provider)


class TestPasskeyProvider(LoginProviderContract):
    @pytest.fixture
    def provider(self) -> PasskeyProvider:
        return PasskeyProvider(Paths.from_env())

    @pytest.fixture
    def valid_login(self, provider: PasskeyProvider, ctx: LoginContext) -> dict[str, Any]:
        key = Authenticator()
        asked = provider.begin(ctx, {"purpose": "enrol"})
        made = key.create(asked, ctx.public_origin)
        provider.enrol(ctx, {"attempt": asked["attempt"], "credential": made})
        asked = provider.begin(ctx, {"purpose": "login"})
        credential = key.get(asked, ctx.public_origin)
        return {"purpose": "login", "attempt": asked["attempt"], "credential": credential}


def test_contract_catches_a_shared_challenge_store() -> None:
    class Shared(StaticProvider):
        store = ChallengeStore()

        def __init__(self) -> None:
            self.challenges = Shared.store

    with pytest.raises(AssertionError):
        LoginProviderContract().test_its_challenges_are_its_own(Shared())
