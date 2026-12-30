"""A reference `@job:<id>` that a message can name (tests/e2e/test_real.py)."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import RefResolver


class Contributor:
    id = owner = "sample-h"

    def register(self, api: Any) -> None:
        found = RefResolver("job", lambda ident: {"label": "Job", "text": f"data of job {ident}"})
        api.points.contribute("core.refs", found)


CONTRIBUTOR = Contributor()
