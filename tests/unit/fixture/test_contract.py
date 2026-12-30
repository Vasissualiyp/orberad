from __future__ import annotations

from typing import Any

from agentctl_core.testing.backend_contract import BackendContract
from agentctl_core.web.fixture import FixtureBackend


class TestFixtureContract(BackendContract):
    settings_sample = ("fixture", "limit", 7)

    def make_backend(self) -> Any:
        return FixtureBackend()

    def start_cwd(self) -> str:
        return "~/src/demo-project"

    def settle(self, backend: Any) -> None:
        backend.step(10)

    def repo_cwd(self) -> str:
        return "~/src/demo-project"
