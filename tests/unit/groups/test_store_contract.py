"""The store meets the group operations of the backend contract."""

from __future__ import annotations

from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentctl_core.agents import records
from agentctl_core.groups import join, rules, store
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.card import card_of
from agentctl_core.model.types import Actor, Agent, Card, Fleet, Registry, StartSpec
from agentctl_core.testing.agents import make_context
from agentctl_core.testing.group_contract import GroupContract


class StoreBackend:
    def __init__(self, ctx: records.Context) -> None:
        self.ctx = ctx
        self.numbers = count(1)

    def create(self, spec: StartSpec | None = None) -> Agent:
        key = f"claude-{next(self.numbers)}"
        return self.ctx.store.create(Agent(key, "box1", "claude", cwd=f"/opt/{key}"))

    def find(self, ref: str) -> Agent:
        rec = self.ctx.store.get(ref.removeprefix("box1/"))
        if rec is None:
            raise NotFound(f"no agent {ref!r}")
        return rec

    def group_op(self, op: str, args: dict, actor: Actor, expect_rev: int | None) -> Registry:
        return store.apply_local(op, actor, expect_rev, args)

    def groups(self) -> Registry:
        return store.view_local()

    def agent(self, ref: str) -> Any:
        fleet = Fleet((card_of(self.find(ref)),), rev=1, epoch="e")
        return SimpleNamespace(card=rules.annotate(fleet, store.view_local()).cards[0])

    def start(self, spec: StartSpec) -> Card:
        result = join.start(spec)
        return self.agent(f"box1/{result.agent.key}").card


class TestStoreContract(GroupContract):
    kind = "claude"
    # worktrees are made by agents.start, for which this suite stands in
    test_start_in_a_new_worktree = None

    @pytest.fixture
    def backend(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        ctx = make_context(tmp_path)
        restore = records.use(ctx)
        backend = StoreBackend(ctx)
        monkeypatch.setattr(store, "finder", lambda known=None: backend.find)
        monkeypatch.setattr(join.route, "start", backend.create)
        yield backend
        restore()

    def start_cwd(self) -> str:
        return "/opt"

    def has(self, *names: str) -> None:
        pass

    def started(self, backend: Any) -> Card:
        return backend.agent(f"box1/{backend.create().key}").card
