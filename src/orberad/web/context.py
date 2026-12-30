"""What a request handler can reach: the services of one server process."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from orberad.auth.audit import Audit
    from orberad.auth.identities import Identities
    from orberad.auth.login import LoginService
    from orberad.auth.pairing import Pairing
    from orberad.auth.ratelimit import RateLimiter
    from orberad.auth.sessions import SessionStore
    from orberad.kernel.bus import Bus
    from orberad.kernel.clock import Clock
    from orberad.kernel.config import Config
    from orberad.kernel.contrib import BootEntry
    from orberad.kernel.journal import Journal
    from orberad.kernel.paths import Paths
    from orberad.kernel.points import Points
    from orberad.kernel.services import Services
    from orberad.web.backend import Backend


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
