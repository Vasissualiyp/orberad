from __future__ import annotations

from orberad.harness.codex import HARNESS
from orberad.testing.harness_contract import HarnessContract


class TestCodexContract(HarnessContract):
    harness = HARNESS
    events = (*HarnessContract.events, "Interrupt")
