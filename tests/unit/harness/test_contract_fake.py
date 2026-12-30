from __future__ import annotations

from orberad.harness.fake import HARNESS
from orberad.testing.harness_contract import HarnessContract


class TestFakeContract(HarnessContract):
    harness = HARNESS
