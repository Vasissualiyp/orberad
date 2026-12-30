from __future__ import annotations

import json
from pathlib import Path

from agentctl_core.harness.opencode import HARNESS
from agentctl_core.testing.harness_contract import HarnessContract


class TestOpencodeContract(HarnessContract):
    harness = HARNESS
    events = (
        "session.created",
        "session.inbox.enqueued",
        "session.execution.started",
        "session.execution.succeeded",
        "session.execution.failed",
        "session.execution.interrupted",
        "permission.asked",
        "permission.replied",
        "form.created",
        "form.replied",
        "form.cancelled",
        "actl.background",
    )

    def test_hooks_use_the_given_command(self, tmp_path: Path) -> None:
        """opencode takes no hook command: our plugin reads it from the environment."""
        spec = self.spec(tmp_path)
        env = self.harness.launch(spec).env
        assert json.loads(env["ACTL_OC_HOOK"]) == [*spec.hook_argv, "opencode"]
