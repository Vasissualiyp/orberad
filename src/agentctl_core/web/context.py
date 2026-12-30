"""What a request handler can reach: the services of one server process."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agentctl_core.auth.audit import Audit
    from agentctl_core.auth.identities import Identities
    from agentctl_core.auth.login import LoginService
    from agentctl_core.auth.pairing import Pairing
    from agentctl_core.auth.ratelimit import RateLimiter
    from agentctl_core.auth.sessions import SessionStore
    from agentctl_core.kernel.bus import Bus
    from agentctl_core.kernel.clock import Clock
    from agentctl_core.kernel.config import Config
    from agentctl_core.kernel.contrib import BootEntry
    from agentctl_core.kernel.journal import Journal
    from agentctl_core.kernel.paths import Paths
    from agentctl_core.kernel.points import Points
    from agentctl_core.kernel.services import Services
    from agentctl_core.web.backend import Backend


@dataclass
class AppContext:
    backend: Backend
    bus: Bus
    points: Points
    services: Services
    config: Config
    paths: Paths
    clock: Clock
    sessions: SessionStore
    pairing: Pairing
    login: LoginService
    identities: Identities
    limiter: RateLimiter
    audit: Audit
    journal: Journal
    hub: Any  # the SSE hub, None outside a server
    assets: Any  # the AssetIndex
    epoch: str
    version: str
    build: str
    instance: str
    public_url: str | None
    report: tuple[BootEntry, ...]
    log: logging.Logger
    auth: Any = (
        None  # auth.runtime.AuthRuntime: the exposure plan, step-up, setup state of this server
    )
    # [agents] answer_from of the config files, never of settings.json
    answer_from: tuple[str, ...] = ()
