from __future__ import annotations

from agentctl_core.harness.fake import HARNESS
from agentctl_core.testing.harness_contract import HarnessContract


class TestFakeContract(HarnessContract):
    harness = HARNESS
