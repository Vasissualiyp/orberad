from __future__ import annotations

from agentctl_core.harness.codex import HARNESS
from agentctl_core.testing.harness_contract import HarnessContract


class TestCodexContract(HarnessContract):
    harness = HARNESS
    events = (*HarnessContract.events, "Interrupt")
