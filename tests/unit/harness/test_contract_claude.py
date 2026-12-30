from __future__ import annotations

from agentctl_core.harness.claude import HARNESS
from agentctl_core.testing.harness_contract import HarnessContract


class TestClaudeContract(HarnessContract):
    harness = HARNESS
