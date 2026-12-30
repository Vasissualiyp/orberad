from __future__ import annotations

from orberad.harness.claude import HARNESS
from orberad.testing.harness_contract import HarnessContract


class TestClaudeContract(HarnessContract):
    harness = HARNESS
